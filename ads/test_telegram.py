import hashlib
import hmac
import json
from time import time
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .authentication import APPROVED_STUDENTS
from .models import Ad, Category, TelegramAccount


TEST_BOT_TOKEN = "123456789:telegram-tests-only"


def init_data(telegram_id=781245, *, age=0, user=None, start_param=None):
    fields = {
        "auth_date": str(int(time()) - age),
        "query_id": "telegram-test-query",
        "user": json.dumps(user if user is not None else {"id": telegram_id, "first_name": "Student"}),
        "signature": "test-signature-included-in-hmac",
    }
    if start_param:
        fields["start_param"] = start_param
    secret = hmac.digest(b"WebAppData", TEST_BOT_TOKEN.encode(), hashlib.sha256)
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


@override_settings(
    TELEGRAM_BOT_TOKEN=TEST_BOT_TOKEN, STUDENT_ACCESS_ONLY=True, AXES_ENABLED=False,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class TelegramTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = get_user_model().objects.create_user("telegram_student", password="Student-pass-26")
        cls.student.groups.add(Group.objects.create(name=APPROVED_STUDENTS))
        cls.unapproved = get_user_model().objects.create_user("unapproved", password="Student-pass-26")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def verify(self, client=None, **kwargs):
        client = client or self.client
        return client.post(reverse("ads:telegram_auth"), {"init_data": init_data(**kwargs)}, content_type="application/json")

    def connect(self):
        return self.client.post(reverse("ads:telegram_connect"), {
            "username": self.student.username, "password": "Student-pass-26",
        })

    def test_signed_telegram_proof_links_existing_student_without_creating_another_account(self):
        count = get_user_model().objects.count()
        self.assertEqual(self.verify().json()["url"], reverse("ads:telegram_connect"))
        self.assertEqual(self.client.get(reverse("ads:my_ads")).status_code, 302)
        self.assertContains(self.client.get(reverse("ads:telegram_connect")), "Подключить аккаунт")
        self.assertRedirects(self.connect(), reverse("ads:ad_list"))
        self.assertEqual(TelegramAccount.objects.get().user, self.student)
        self.assertEqual(get_user_model().objects.count(), count)
        other = Client()
        self.assertEqual(self.verify(other).json()["url"], reverse("ads:ad_list"))
        self.assertEqual(other.get(reverse("ads:my_ads")).status_code, 200)
        self.assertEqual(int(other.session["_auth_user_id"]), self.student.pk)

    @override_settings(STUDENT_ACCESS_ONLY=False, EMAIL_VERIFICATION_REQUIRED=False)
    def test_new_telegram_user_can_register_and_return_to_link_the_account(self):
        connect_url = reverse("ads:telegram_connect")
        register_url = reverse("ads:register")
        self.assertEqual(self.verify().json()["url"], connect_url)
        self.assertContains(self.client.get(connect_url), f'href="{register_url}">Создать аккаунт Доски')

        response = self.client.post(register_url, {
            "username": "telegram_new", "first_name": "Анна", "email": "telegram-new@example.org",
            "password1": "New-student-26", "password2": "New-student-26",
        })
        self.assertRedirects(response, connect_url)
        self.assertFalse(TelegramAccount.objects.exists())

        response = self.client.post(connect_url, {"username": "telegram_new", "password": "New-student-26"})
        self.assertRedirects(response, reverse("ads:ad_list"))
        self.assertEqual(TelegramAccount.objects.get().user.username, "telegram_new")

    def test_invalid_expired_and_ambiguous_proofs_cannot_start_a_session(self):
        proofs = (
            init_data().replace("Student", "Impostor"),
            init_data(age=301), init_data(age=-40), init_data() + "&auth_date=0",
            init_data(user={"id": True}), init_data(user={"id": "781245"}),
            init_data(user={"id": -1}), init_data(user={"id": 2**52}),
            init_data(user={"username": self.student.username}),
            "{}", "user=%&hash=abc",
        )
        for raw in proofs:
            with self.subTest(raw=raw):
                response = self.client.post(reverse("ads:telegram_auth"), {"init_data": raw}, content_type="application/json")
                self.assertEqual(response.status_code, 400)
                self.assertNotIn("_auth_user_id", self.client.session)
        self.assertFalse(TelegramAccount.objects.exists())

    def test_closed_student_access_applies_to_linking_and_later_telegram_sign_in(self):
        self.verify()
        self.assertNotContains(self.client.get(reverse("ads:telegram_connect")), "Создать аккаунт Доски")
        self.client.post(reverse("ads:telegram_connect"), {"username": "unapproved", "password": "Student-pass-26"})
        self.assertFalse(TelegramAccount.objects.exists())
        self.assertNotIn("_auth_user_id", self.client.session)
        self.connect()
        self.student.groups.clear()
        self.assertEqual(self.verify(Client()).status_code, 403)
        self.student.groups.add(Group.objects.get(name=APPROVED_STUDENTS))
        self.student.is_active = False
        self.student.save(update_fields=["is_active"])
        self.assertEqual(self.verify(Client()).status_code, 403)

    def test_account_links_cannot_be_replaced_or_claimed_by_a_different_user(self):
        self.verify()
        self.connect()
        stranger = Client()
        self.unapproved.groups.add(Group.objects.get(name=APPROVED_STUDENTS))
        stranger.force_login(self.unapproved)
        self.assertEqual(self.verify(stranger).status_code, 409)
        self.assertEqual(TelegramAccount.objects.get().user, self.student)
        self.verify(telegram_id=99922)
        response = self.client.post(reverse("ads:telegram_connect"))
        self.assertContains(response, "уже подключён другой Telegram")
        self.assertEqual(TelegramAccount.objects.get().telegram_id, 781245)

    def test_removing_link_revokes_other_telegram_sessions_but_preserves_website_access(self):
        self.verify()
        self.connect()
        normal = Client()
        normal.force_login(self.student)
        url = reverse("ads:telegram_disconnect")
        self.assertEqual(normal.get(url).status_code, 405)
        self.assertRedirects(normal.post(url), reverse("ads:settings"))
        self.assertFalse(TelegramAccount.objects.exists())
        # Reconnecting must keep sessions from the previous link revoked.
        new_session = Client()
        self.verify(new_session)
        new_session.post(reverse("ads:telegram_connect"), {
            "username": self.student.username, "password": "Student-pass-26",
        })
        self.assertEqual(self.client.get(reverse("ads:my_ads")).status_code, 302)
        self.assertEqual(normal.get(reverse("ads:my_ads")).status_code, 200)

    def test_telegram_and_website_share_listings_chat_and_favorites(self):
        self.verify()
        self.connect()
        normal = Client()
        normal.force_login(self.student)
        category = Category.objects.create(name="Учебники")
        form_url = reverse("ads:ad_create")
        self.assertNotContains(self.client.get(form_url), "data-ad-tip-auto")
        self.assertContains(normal.get(form_url), "data-ad-tip-auto")
        response = self.client.post(reverse("ads:ad_create"), {
            "title": "Учебник по информатике", "description": "Для первого курса",
            "category": category.pk, "price_type": "fixed", "price": "300",
            "condition": "used", "kind": "sell", "status": "active",
        }, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 201)
        ad = Ad.objects.get(pk=response.json()["id"])
        self.assertEqual(ad.author, self.student)
        self.assertContains(normal.get(reverse("ads:my_ads")), ad.title)
        from campus.models import CampusMessage

        message = normal.post(reverse("campus:chat"), {"body": "Сообщение с сайта", "kind": "general"})
        self.assertEqual(message.status_code, 302)
        self.assertContains(self.client.get(reverse("campus:chat")), "Сообщение с сайта")
        self.assertEqual(CampusMessage.objects.filter(author=self.student).count(), 1)
        normal.post(reverse("ads:toggle_favorite", args=[ad.pk]))
        self.assertContains(self.client.get(reverse("ads:favorite_list")), ad.title)

    def test_csrf_frame_policy_and_production_cookie_flags(self):
        protected = Client(enforce_csrf_checks=True)
        auth = reverse("ads:telegram_auth")
        self.assertEqual(protected.post(auth, {"init_data": init_data()}).status_code, 403)
        entry = protected.get(reverse("ads:telegram_entry"), secure=True)
        self.assertNotIn("X-Frame-Options", entry)
        self.assertIn("frame-ancestors", entry["Content-Security-Policy"])
        for cookie in ("sessionid", "csrftoken"):
            self.assertEqual(entry.cookies[cookie]["samesite"], "None")
            self.assertTrue(entry.cookies[cookie]["secure"])
        self.assertEqual(protected.get("/admin/", secure=True)["X-Frame-Options"], "DENY")
        self.assertEqual(Client().get("/")["X-Frame-Options"], "DENY")
        self.assertEqual(self.client.get(auth).status_code, 405)
        self.assertEqual(self.client.post(auth, "x" * 17000, content_type="application/json").status_code, 413)

    @override_settings(TELEGRAM_BOT_TOKEN="", DEBUG=False)
    def test_disabled_integration_and_preview_do_not_offer_telegram_login(self):
        response = self.client.post(reverse("ads:telegram_auth"), {"init_data": init_data()}, content_type="application/json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.client.get(reverse("ads:telegram_preview")).status_code, 404)
        self.assertFalse(TelegramAccount.objects.exists())
