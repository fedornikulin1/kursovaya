from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from ads.models import Ad, Category, Message, Response
from .models import CampusMessage, Meeting


@override_settings(STORAGES={
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class CampusStatisticsTests(TestCase):
    def test_statistics_counts_first_responses_and_confirmed_transfers_in_selected_period(self):
        cache.clear()
        self.addCleanup(cache.clear)
        users = get_user_model().objects
        requester = users.create_user("requester")
        responder = users.create_user("responder")
        staff = users.create_user("staff", is_staff=True)
        admin = users.create_superuser("admin")
        started = timezone.now() - timedelta(hours=4)
        private, public, unanswered, old = [
            CampusMessage.objects.create(author=requester, kind="wanted", body=body)
            for body in ("Ищу линейку", "Ищу лампу", "Ищу калькулятор", "Давний запрос")
        ]
        CampusMessage.objects.filter(pk__in=[private.pk, public.pk, unanswered.pk]).update(created_at=started)
        CampusMessage.objects.filter(pk=old.pk).update(created_at=started - timedelta(days=35))
        for target, author, minutes in ((public, requester, 1), (public, responder, 25), (private, responder, 60)):
            reply = CampusMessage.objects.create(reply_to=target, author=author, body="Могу подойти")
            CampusMessage.objects.filter(pk=reply.pk).update(created_at=started + timedelta(minutes=minutes))

        self.client.force_login(responder)
        reply = self.client.post(reverse("campus:offer_wanted", args=[private.pk]), {"text": "У меня есть"})
        self.assertEqual(reply.status_code, 302)
        offer = Message.objects.get(wanted_request=private)
        Message.objects.filter(pk=offer.pk).update(created_at=started + timedelta(minutes=5))

        category = Category.objects.create(name="Статистика")
        ad = Ad.objects.create(author=responder, category=category, title="Книга", price=10)
        thread = Response.objects.create(ad=ad, user=requester)
        for state in (Meeting.Status.COMPLETED, Meeting.Status.ON_LOAN, Meeting.Status.PROPOSED):
            Meeting.objects.create(
                ad=ad, conversation=thread, proposed_by=requester, place_note="В холле",
                starts_at=started, ends_at=started + timedelta(hours=1), status=state,
                is_loan=state == Meeting.Status.ON_LOAN,
                return_on=timezone.localdate() if state == Meeting.Status.ON_LOAN else None,
            )

        url = reverse("admin:campus_statistics")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(admin)
        response = self.client.get(url)
        self.assertContains(response, "2 из 3")
        self.assertEqual(response.context["average_response_time"], timedelta(minutes=15))
        self.assertEqual(response.context["confirmed_transfers"], 2)
        self.assertContains(self.client.get(url, {"period": "all"}), "2 из 4")
