from datetime import timedelta
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from campus.models import CampusMessage, Meeting

from .models import Ad, Category, Notification, Response, SavedSearch


@override_settings(STORAGES={
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class NotificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.reader = users.create_user("watcher")
        cls.seller = users.create_user("publisher")
        cls.category = Category.objects.create(name="Учебные вещи")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def listing(self, title, **fields):
        return Ad.objects.create(
            title=title, author=fields.pop("author", self.seller), category=self.category,
            price=fields.pop("price", 700), **fields,
        )

    def test_saved_search_notifies_once_for_a_matching_first_publication(self):
        old = self.listing("Калькулятор старый")
        draft = self.listing("Калькулятор из черновика", status=Ad.Status.DRAFT)
        self.assertIsNone(draft.published_at)
        self.client.force_login(self.reader)
        save_url = reverse("ads:save_search")
        for filters in ({"q": "Калькулятор", "price_max": 800}, {"category": self.category.pk, "price_max": 800}):
            self.client.post(f"{save_url}?{urlencode(filters)}")
        self.assertEqual(SavedSearch.objects.count(), 2)
        self.listing("Калькулятор дорогой", price=1200)
        self.listing("Калькулятор мой", author=self.reader)
        draft.status = Ad.Status.ACTIVE
        draft.save(update_fields=["status"])
        count_url = reverse("ads:notification_count")
        self.assertEqual(self.client.get(count_url).json(), {"unread": 1})
        self.assertEqual(self.client.get(count_url).json(), {"unread": 1})
        notice = Notification.objects.get(user=self.reader)
        self.assertEqual(notice.listing, draft)
        self.assertNotEqual(notice.listing, old)
        inbox = reverse("ads:notifications")
        self.assertContains(self.client.get(inbox), draft.title)
        open_url = reverse("ads:notification_open", args=[notice.pk])
        self.assertEqual(self.client.get(open_url).status_code, 405)
        self.client.force_login(self.seller)
        self.assertEqual(self.client.post(open_url).status_code, 404)
        self.client.force_login(self.reader)
        self.assertRedirects(self.client.post(open_url), draft.get_absolute_url())
        self.assertEqual(self.client.get(count_url).json(), {"unread": 0})

        recent = self.listing("Калькулятор ещё один")
        self.assertEqual(self.client.get(count_url).json(), {"unread": 1})
        recent.status = Ad.Status.ARCHIVED
        recent.save(update_fields=["status"])
        self.assertNotContains(self.client.get(inbox), recent.title)
        self.assertEqual(self.client.get(count_url).json(), {"unread": 0})

    def test_private_wanted_reply_notifies_only_asker_and_read_all_includes_new_matches(self):
        request = CampusMessage.objects.create(author=self.reader, body="Ищу инженерный калькулятор", kind="wanted")
        self.client.force_login(self.seller)
        reply = self.client.post(reverse("campus:offer_wanted", args=[request.pk]), {"text": "Есть такой"})
        self.assertEqual(reply.status_code, 302)
        self.assertEqual(self.client.get(reverse("ads:notification_count")).json(), {"unread": 0})
        self.client.force_login(self.reader)
        offer = Notification.objects.get(user=self.reader)
        self.assertEqual(offer.get_absolute_url(), reply.url)
        self.assertContains(self.client.get(reverse("ads:notifications")), "На ваш запрос откликнулись")
        SavedSearch.objects.create(user=self.reader, query_string=urlencode({"q": "Калькулятор"}))
        self.listing("Калькулятор рядом")
        self.client.post(reverse("ads:notifications_read_all"))
        self.assertEqual(Notification.objects.filter(user=self.reader, read_at__isnull=False).count(), 2)

    def test_availability_notice_repeats_after_renewal_and_archive_removes_listing(self):
        now = timezone.now()
        old = self.listing("Старая лампа", published_at=now - timedelta(days=31))
        self.listing("Свежая книга", published_at=now - timedelta(days=29))
        self.listing("Уже в архиве", status=Ad.Status.ARCHIVED, published_at=now - timedelta(days=31))
        self.client.force_login(self.seller)
        inbox = reverse("ads:notifications")
        count = reverse("ads:notification_count")
        self.assertEqual(self.client.get(count).json(), {"unread": 1})
        self.assertContains(self.client.get(inbox), "Вещь ещё доступна?")
        reminder = Notification.objects.get(kind=Notification.Kind.AVAILABILITY, listing=old)
        review = reverse("ads:notification_review_listing", args=[reminder.pk])

        self.assertEqual(self.client.get(review).status_code, 405)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(review, {"action": "archive"}).status_code, 404)
        self.client.force_login(self.seller)
        self.assertRedirects(self.client.post(review, {"action": "renew"}), inbox)
        old.refresh_from_db()
        self.assertGreaterEqual(old.availability_reviewed_at, now)
        self.assertEqual(self.client.get(count).json(), {"unread": 0})

        Ad.objects.filter(pk=old.pk).update(availability_reviewed_at=now - timedelta(days=31))
        self.assertEqual(self.client.get(count).json(), {"unread": 1})
        new_reminder = Notification.objects.get(kind=Notification.Kind.AVAILABILITY, listing=old)
        self.assertNotEqual(reminder.pk, new_reminder.pk)
        archive = reverse("ads:notification_review_listing", args=[new_reminder.pk])
        self.assertRedirects(self.client.post(archive, {"action": "archive"}), inbox)
        old.refresh_from_db()
        self.assertEqual(old.status, Ad.Status.ARCHIVED)
        self.client.logout()
        self.assertEqual(self.client.get(old.get_absolute_url()).status_code, 404)

    def test_availability_archive_preserves_an_active_reservation(self):
        now = timezone.now()
        listing = self.listing("Лампа по брони", published_at=now - timedelta(days=31))
        thread = Response.objects.create(ad=listing, user=self.reader)
        Meeting.objects.create(
            ad=listing, conversation=thread, proposed_by=self.reader, place_note="В холле",
            starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=2),
            status=Meeting.Status.CONFIRMED,
        )
        self.client.force_login(self.seller)
        self.client.get(reverse("ads:notifications"))
        reminder = Notification.objects.get(kind=Notification.Kind.AVAILABILITY, listing=listing)
        url = reverse("ads:notification_review_listing", args=[reminder.pk])
        response = self.client.post(url, {"action": "archive"}, follow=True)
        self.assertContains(response, "Сначала завершите передачу или отмените встречу")
        listing.refresh_from_db()
        self.assertEqual(listing.status, Ad.Status.ACTIVE)
        self.assertTrue(Notification.objects.filter(pk=reminder.pk).exists())

    def test_popup_renders_only_the_owners_notifications_and_actions_return_json(self):
        old = self.listing("Моя тестовая лампа", published_at=timezone.now() - timedelta(days=31))
        self.listing("Чужая тестовая лампа", author=self.reader, published_at=old.published_at)
        preview = reverse("ads:notification_preview")
        self.assertEqual(self.client.get(preview).status_code, 302)
        self.client.force_login(self.seller)
        panel = self.client.get(preview).json()
        self.assertEqual(panel["unread"], 1)
        self.assertIn(old.title, panel["html"])
        self.assertNotIn("Чужая тестовая лампа", panel["html"])

        self.assertEqual(self.client.post(reverse("ads:notifications_read_all"), HTTP_ACCEPT="application/json").status_code, 200)
        self.assertEqual(self.client.get(preview).json()["unread"], 0)
        notice = Notification.objects.get(user=self.seller, listing=old)
        response = self.client.post(
            reverse("ads:notification_review_listing", args=[notice.pk]), {"action": "renew"}, HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("30 дней", response.json()["message"])
        self.assertNotIn(old.title, self.client.get(preview).json()["html"])
