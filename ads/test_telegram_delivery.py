from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Ad, Category, Message, Notification, Response, TelegramAccount
from .test_telegram import TEST_BOT_TOKEN, init_data


@override_settings(
    TELEGRAM_BOT_TOKEN=TEST_BOT_TOKEN,
    TELEGRAM_BOT_USERNAME="test_board_bot",
    TELEGRAM_BOT_WEBHOOK_SECRET="webhook-demo",
    TELEGRAM_DELIVERY_KEY="runner-demo",
    STUDENT_ACCESS_ONLY=False,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class TelegramDeliveryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("reader")
        cls.peer = get_user_model().objects.create_user("seller")
        cls.link = TelegramAccount.objects.create(user=cls.user, telegram_id=781245)
        cls.thread = Response.objects.create(user=cls.user, direct_peer=cls.peer)

    def request_json(self, route, data, **headers):
        return self.client.post(reverse(route), data, content_type="application/json", headers=headers)

    def bot(self, text, kind="private"):
        return self.request_json("ads:telegram_bot", {"message": {
            "text": text, "chat": {"type": kind, "id": self.link.telegram_id},
            "from": {"id": self.link.telegram_id, "is_bot": False},
        }}, **{"X-Telegram-Bot-Api-Secret-Token": "webhook-demo"})

    def delivery(self, **data):
        return self.request_json("ads:telegram_delivery", data, Authorization="Bearer runner-demo")

    def claim(self):
        response = self.delivery(action="claim")
        self.assertEqual(response.status_code, 200)
        return response.json()["deliveries"]

    def test_webhook_auth_and_welcome_are_separate_from_subscriptions(self):
        self.assertEqual(self.request_json("ads:telegram_bot", {}).status_code, 403)
        self.assertEqual(self.bot("/start", "group").json(), {})
        response = self.bot("/start settings").json()
        self.assertEqual(response["method"], "sendMessage")
        self.assertIn("Привет", response["text"])
        self.assertTrue(response["reply_markup"]["is_persistent"])
        self.assertIn("🔔 Уведомления", str(response["reply_markup"]))
        self.link.refresh_from_db()
        self.assertTrue(self.link.bot_can_write)
        self.assertIsNone(self.link.alerts_enabled_at)
        self.assertIsNone(self.link.reminders_enabled_at)

    def test_preferences_require_account_and_permission(self):
        self.client.force_login(self.user)
        url = reverse("ads:telegram_preferences")
        self.client.post(url, {"alerts": "on", "write_granted": "1"})
        self.link.refresh_from_db()
        self.assertIsNone(self.link.alerts_enabled_at)
        self.bot("/start")
        self.client.post(url, {"alerts": "on"})
        self.link.refresh_from_db()
        self.assertIsNotNone(self.link.alerts_enabled_at)
        self.assertIsNone(self.link.reminders_enabled_at)
        self.bot("/stop")
        self.link.refresh_from_db()
        self.assertIsNone(self.link.alerts_enabled_at)

    def test_runner_invite_shares_the_mini_app_and_groups_get_no_reply(self):
        message = {"chat": {"type": "private", "id": self.link.telegram_id},
                   "from": {"id": self.link.telegram_id}, "text": "/invite"}
        response = self.delivery(action="bot-message", message=message)
        self.assertEqual(response.status_code, 200)
        button = response.json()["reply"]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(button["text"], "Пригласить друга")
        share_link = urlsplit(button["url"])
        self.assertEqual(share_link.netloc, "t.me")
        self.assertEqual(parse_qs(share_link.query)["url"], ["https://t.me/test_board_bot?startapp=home"])
        message["chat"]["type"] = "group"
        self.assertIsNone(self.delivery(action="bot-message", message=message).json()["reply"])

    def test_signed_app_launch_can_open_notification_settings(self):
        signed = init_data(start_param="settings", user={"id": self.link.telegram_id, "allows_write_to_pm": True})
        response = self.request_json("ads:telegram_auth", {"init_data": signed})
        self.assertEqual(response.json(), {"url": "/settings/"})
        self.link.refresh_from_db()
        self.assertTrue(self.link.bot_can_write)

    def test_only_unread_post_opt_in_activity_and_no_message_text_go_to_runner(self):
        old = Message.objects.create(response=self.thread, sender=self.peer, text="Старое сообщение")
        now = timezone.now()
        Message.objects.filter(pk=old.pk).update(created_at=now - timedelta(minutes=2))
        TelegramAccount.objects.filter(pk=self.link.pk).update(bot_can_write=True, alerts_enabled_at=now - timedelta(minutes=1))
        Message.objects.create(response=self.thread, sender=self.peer, text="Личное содержимое")
        Message.objects.create(response=self.thread, sender=self.peer, text="Уже прочитано", read_at=now)
        Message.objects.create(response=self.thread, sender=self.user, text="Отправлено самим получателем")
        category = Category.objects.create(name="Учебники")
        listing = Ad.objects.create(title="Вещь для поиска", description="Описание", category=category, author=self.peer, price=100)
        Notification.objects.create(user=self.user, kind=Notification.Kind.SEARCH, listing=listing)
        self.assertEqual(self.request_json("ads:telegram_delivery", {"action": "claim"}).status_code, 403)
        plan, = self.claim()
        self.assertIn("Новых личных сообщений: 1", plan["message"]["text"])
        self.assertIn("Новых уведомлений: 1", plan["message"]["text"])
        self.assertNotIn("Личное содержимое", str(plan))
        self.assertEqual(self.claim(), [])
        self.assertEqual(self.delivery(action="ack", receipt=plan["receipt"], status="sent").status_code, 200)
        self.assertEqual(self.claim(), [])

    def test_blocking_the_bot_revokes_both_subscriptions(self):
        now = timezone.now()
        TelegramAccount.objects.filter(pk=self.link.pk).update(bot_can_write=True, alerts_enabled_at=now, reminders_enabled_at=now)
        Message.objects.create(response=self.thread, sender=self.peer, text="Проверка")
        plan, = self.claim()
        self.delivery(action="ack", receipt=plan["receipt"], status="blocked")
        self.link.refresh_from_db()
        self.assertFalse(self.link.bot_can_write)
        self.assertIsNone(self.link.alerts_enabled_at)
        self.assertIsNone(self.link.reminders_enabled_at)

    def test_reminder_is_separate_and_only_due_after_two_weeks(self):
        now = timezone.now()
        TelegramAccount.objects.filter(pk=self.link.pk).update(bot_can_write=True, reminders_enabled_at=now)
        category = Category.objects.create(name="Учебники")
        Ad.objects.create(title="Книга", description="Учебник", category=category, author=self.peer, price=100)
        self.assertEqual(self.claim(), [])
        TelegramAccount.objects.filter(pk=self.link.pk).update(reminders_enabled_at=now - timedelta(days=14))
        plan, = self.claim()
        self.assertIn("появились новые объявления", plan["message"]["text"])
        self.delivery(action="ack", receipt=plan["receipt"], status="sent")
        self.assertEqual(self.claim(), [])

    def interact(self, text="", **fields):
        self.number = getattr(self, "number", 0) + 1
        message = {
            "chat": {"id": self.link.telegram_id, "type": "private"},
            "from": {"id": self.link.telegram_id},
            "message_id": self.number, "text": text, **fields,
        }
        response = self.request_json("ads:telegram_bot", {"message": message}, **{
            "X-Telegram-Bot-Api-Secret-Token": "webhook-demo", "X-Doska-Worker": "1",
        })
        return response.json()["reply"]

    def test_reply_requires_confirmation_and_duplicate_cannot_send_again(self):
        Message.objects.create(response=self.thread, sender=self.peer, text="Есть в наличии?")
        choice = self.interact("✉️ Сообщения")["reply_markup"]["keyboard"][0][0]["text"]
        self.assertIn("Есть в наличии?", self.interact(choice)["text"])
        self.assertIn("Отправить ответ?", self.interact("Да, можно забрать")["text"])
        self.assertFalse(Message.objects.filter(sender=self.user).exists())
        sent = self.interact("Отправить")
        self.assertIn("отправлен", sent["text"])
        self.assertTrue(sent["reply_markup"]["is_persistent"])
        self.assertIsNone(self.interact("Отправить", message_id=self.number))
        self.assertEqual(Message.objects.get(sender=self.user).text, "Да, можно забрать")

    def test_main_keyboard_and_navigation_without_slash_commands(self):
        menu = self.interact("Меню")
        labels = [button["text"] for row in menu["reply_markup"]["keyboard"] for button in row]
        self.assertEqual(len(labels), 6)
        for label in labels:
            self.assertIn(label, menu["text"])
        for label, target in (
            ("🔎 Каталог", "startapp=home"), ("🔔 Уведомления", "startapp=settings"),
            ("🤝 Пригласить друга", "t.me/share/url"), ("💡 Помощь", "startapp=help"),
        ):
            self.assertIn(target, str(self.interact(label)["reply_markup"]))
        self.assertIn("назовём", self.interact("➕ Разместить")["text"])
        self.assertEqual(self.interact("Отмена")["reply_markup"], menu["reply_markup"])
        self.assertFalse(Ad.objects.exists())

    def test_create_with_photo_and_retry(self):
        import base64
        from io import BytesIO
        from PIL import Image

        Category.objects.create(name="Учебники")
        for text in ("/sell", "Физика", "Продам", "Учебники", "Для первого курса", "Б/у", "199,50"):
            self.interact(text)
        self.assertIn("Физика", self.interact(photo=[{"file_id": "photo-1", "file_size": 800}])["text"])
        self.assertEqual(self.interact("Опубликовать"), {"download_photo": "photo-1"})
        self.assertFalse(Ad.objects.exists())
        buf = BytesIO()
        Image.new("RGB", (10, 10)).save(buf, "JPEG")
        result = self.interact("Опубликовать", message_id=self.number, image_data=base64.b64encode(buf.getvalue()).decode())
        self.assertIn("Опубликовано", result["text"])
        self.assertIsNone(self.interact("Опубликовать", message_id=self.number - 1))
        ad = Ad.objects.get()
        self.assertEqual(ad.author, self.user)
        self.assertEqual(str(ad.price), "199.50")
        self.assertTrue(ad.image)

    def test_cancel_and_blocked_account_cannot_publish(self):
        Category.objects.create(name="Учебники")
        for text in ("/sell", "Физика", "Отдам бесплатно", "Учебники", "Для первого курса", "Б/у", "Без фото"):
            self.interact(text)
        self.interact("/cancel")
        self.interact("Опубликовать")
        self.assertFalse(Ad.objects.exists())
        self.user.is_active = False
        self.user.save()
        self.assertIn("подключи аккаунт", self.interact("/messages")["text"])
