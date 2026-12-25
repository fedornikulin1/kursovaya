import json
import re
from datetime import timedelta
from secrets import compare_digest
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import F, Max, Q
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .authentication import may_sign_in
from .models import Message, TelegramAccount
from .notifications import sync_notifications, visible_notifications
from .selectors import catalogue
from .telegram_auth import APP_DESTINATIONS
from .telegram_dialog import MENU_COMMANDS, handle_dialog, main_menu


LEASE_TIME = timedelta(minutes=12)
REMINDER_INTERVAL = timedelta(days=14)
DELIVERY_SALT = "telegram-delivery"
BATCH_SIZE = 40
MENU_GUIDE = (
    "🔎 Каталог — найти вещи, продукты и услуги рядом.\n\n"
    "✉️ Сообщения — выбрать диалог, прочитать последнее сообщение и ответить здесь.\n\n"
    "➕ Разместить — составить объявление с фото и проверить его перед публикацией.\n\n"
    "🔔 Уведомления — выбрать, о каких событиях писать в Telegram.\n\n"
    "🤝 Пригласить друга — поделиться ссылкой на Доску.\n\n"
    "💡 Помощь — посмотреть подсказки и написать в поддержку."
)


def app_link(section):
    return f"https://t.me/{settings.TELEGRAM_BOT_USERNAME}?startapp={section}"


def bot_message(chat_id, text, links):
    return {
        "chat_id": chat_id,
        "text": text,
        "reply_markup": {"inline_keyboard": [
            [{"text": label, "url": app_link(section)}] for label, section in links
        ]},
    }


def invite_link():
    return "https://t.me/share/url?" + urlencode({
        "url": app_link("home"),
        "text": "ДоскаСВФУ — объявления и чат кампуса прямо в Telegram.",
    })


def opted_out():
    return {"alerts_enabled_at": None, "reminders_enabled_at": None, "delivery_lease_until": None}


def json_object(request, limit=128 * 1024):
    if len(request.body) > limit:
        return {}
    try:
        data = json.loads(request.body)
    except (ValueError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


def secret_matches(expected, received):
    return bool(expected and compare_digest(expected.encode(), received.encode()))


def bot_enabled():
    return settings.TELEGRAM_BOT_TOKEN and re.fullmatch(r"[A-Za-z0-9_]{5,32}", settings.TELEGRAM_BOT_USERNAME)


@csrf_exempt
@require_POST
def webhook(request):
    if not bot_enabled() or not secret_matches(
        settings.TELEGRAM_BOT_WEBHOOK_SECRET, request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""),
    ):
        return HttpResponse(status=403)
    worker = request.headers.get("X-Doska-Worker") == "1"
    update = json_object(request, limit=1024 * 1024 if worker else 128 * 1024)
    reply = message_reply(update.get("message"), interactive=worker)
    if worker:
        return JsonResponse({"reply": reply})
    return JsonResponse({"method": "sendMessage", **reply} if reply else {})


def message_reply(message, *, interactive=False):
    if not isinstance(message, dict):
        return None
    chat, sender = message.get("chat"), message.get("from")
    if not isinstance(chat, dict) or not isinstance(sender, dict):
        return None
    chat_id = chat.get("id")
    if chat.get("type") != "private" or type(chat_id) is not int or not 0 < chat_id < 2**52 or sender.get("id") != chat_id or sender.get("is_bot"):
        return None
    accounts = TelegramAccount.objects.filter(telegram_id=chat_id)
    if "write_access_allowed" in message:
        accounts.update(bot_can_write=True)
        return None
    text = message.get("text")
    command = text.split(maxsplit=1)[0].split("@", 1)[0].lower() if isinstance(text, str) and text.strip() else ""
    if isinstance(text, str):
        command = MENU_COMMANDS.get(text.strip(), command)
        if text.strip().casefold() in ("меню", "главное меню", "начать"):
            command = "/menu"
    if interactive:
        result = handle_dialog(chat_id, message, command)
        if result is not None:
            return result or None
    if command in ("/start", "/menu"):
        accounts.update(bot_can_write=True)
        intro = "Привет! Это ДоскаСВФУ." if command == "/start" else "Главное меню"
        if not accounts.exists():
            intro += " Сначала нажми «Каталог» и подключи свой аккаунт Доски."
        return {"chat_id": chat_id, **main_menu(f"{intro}\n\n{MENU_GUIDE}")}
    elif command == "/invite":
        reply = "Поделись ДоскаСВФУ с другом. Нажми кнопку и выбери, кому отправить ссылку."
        links = []
    elif command == "/catalog":
        reply = "Ищи по названию, категории или общежитию. При первом запуске можно создать аккаунт или войти в существующий."
        links = [("Открыть каталог", "home")]
    elif command in ("/messages", "/sell"):
        reply = "Открой Доску и подключи аккаунт с доступом к площадке. Затем вернись в чат и нажми кнопку ещё раз."
        links = [("Открыть Доску", "home")]
    elif command == "/stop":
        accounts.update(**opted_out())
        reply = "Подписки на сообщения и напоминания отключены. Их можно снова включить в настройках Доски."
        links = [("Настройки", "settings")]
    elif command == "/settings":
        accounts.update(bot_can_write=True)
        reply = "В настройках Доски можно отдельно включить уведомления о новых событиях и редкие напоминания."
        links = [("Настроить уведомления", "settings")]
    elif command == "/call":
        reply = ("Открой объявление или диалог по нему и нажми «Позвонить», если автор разрешил звонки. "
                 "Если автор указал Telegram, открой его профиль и нажми значок звонка в Telegram.")
        links = [("Открыть каталог", "home")]
    elif command == "/help":
        reply = (MENU_GUIDE + "\n\nЧтобы прервать действие, нажми «Отмена». Если кнопки скрылись, напиши «Меню». "
                 "Для звонка открой объявление и нажми «Позвонить», если продавец разрешил звонки.")
        links = [("Написать в поддержку", "help"), ("Открыть Доску", "home")]
    else:
        return {"chat_id": chat_id, **main_menu("Выбери действие на клавиатуре под сообщением.\n\n" + MENU_GUIDE)}
    response = bot_message(chat_id, reply, links)
    if command == "/invite":
        response["reply_markup"]["inline_keyboard"].append([{"text": "Пригласить друга", "url": invite_link()}])
    return response


def summarize(queryset):
    last_id = queryset.aggregate(last_id=Max("pk"))["last_id"]
    return (queryset.filter(pk__lte=last_id).count(), last_id) if last_id else (0, None)


def alert_plan(account):
    user = account.user
    sync_notifications(user)
    unread_messages = Message.objects.filter(
        Q(response__user=user) | Q(response__ad__author=user) | Q(response__direct_peer=user),
        read_at__isnull=True, created_at__gte=account.alerts_enabled_at, pk__gt=account.alerted_message_id,
    ).exclude(sender=user)
    unread_notifications = visible_notifications(user).filter(
        read_at__isnull=True, created_at__gte=account.alerts_enabled_at, pk__gt=account.alerted_notification_id,
    )
    message_count, message_id = summarize(unread_messages)
    notification_count, notification_id = summarize(unread_notifications)
    if not message_count and not notification_count:
        return None
    text = ["На Доске есть новое."]
    links = []
    updates = {}
    if message_count:
        text.append(f"Новых личных сообщений: {message_count}.")
        text.append("Чтобы ответить здесь, нажми «Сообщения» на клавиатуре бота.")
        links.append(("Открыть переписки в приложении", "inbox"))
        updates["alerted_message_id"] = message_id
    if notification_count:
        text.append(f"Новых уведомлений: {notification_count}.")
        links.append(("Уведомления", "notifications"))
        updates["alerted_notification_id"] = notification_id
    return bot_message(account.telegram_id, "\n".join(text), links), updates


def reminder_plan(account, now):
    since = max(account.reminded_at or account.reminders_enabled_at, account.reminders_enabled_at)
    if since > now - REMINDER_INTERVAL:
        return None
    if not catalogue().filter(published_at__gt=since).exclude(author=account.user).exists():
        return None
    message = bot_message(account.telegram_id, "На Доске появились новые объявления. Загляни, если ищешь что-то для учёбы или общежития.", [
        ("Свежие объявления", "home"), ("Настройки напоминаний", "settings"),
    ])
    return message, {"reminded_at": now.isoformat()}


@transaction.atomic
def claim_one(account_id, now):
    account = TelegramAccount.objects.select_for_update().select_related("user").filter(pk=account_id).first()
    if not account or not account.bot_can_write or not may_sign_in(account.user):
        return None
    if account.delivery_lease_until and account.delivery_lease_until > now:
        return None
    plan = alert_plan(account) if account.alerts_enabled_at else None
    if plan is None and account.reminders_enabled_at:
        plan = reminder_plan(account, now)
    account.delivery_checked_at = now
    account.delivery_lease_until = now + LEASE_TIME if plan else None
    account.save(update_fields=["delivery_checked_at", "delivery_lease_until"])
    if plan:
        message, updates = plan
        proof = signing.dumps({"id": account.pk, "lease": account.delivery_lease_until.isoformat(), "updates": updates}, salt=DELIVERY_SALT)
        return {"receipt": proof, "message": message}
    return None


@csrf_exempt
@require_POST
def delivery(request):
    expected = f"Bearer {settings.TELEGRAM_DELIVERY_KEY}" if settings.TELEGRAM_DELIVERY_KEY else ""
    if not bot_enabled() or not secret_matches(expected, request.headers.get("Authorization", "")):
        return HttpResponse(status=403)
    data = json_object(request)
    if data.get("action") == "bot-message":
        return JsonResponse({"reply": message_reply(data.get("message"))})
    if data.get("action") == "claim":
        now = timezone.now()
        TelegramAccount.objects.filter(bot_state__expires__lt=int(now.timestamp())).update(bot_state={})
        due = TelegramAccount.objects.filter(bot_can_write=True, user__is_active=True).filter(
            Q(alerts_enabled_at__isnull=False) | Q(reminders_enabled_at__isnull=False),
            Q(delivery_lease_until__isnull=True) | Q(delivery_lease_until__lte=now),
        ).order_by(F("delivery_checked_at").asc(nulls_first=True), "pk")
        plans = [claim_one(pk, now) for pk in list(due.values_list("pk", flat=True)[:BATCH_SIZE])]
        return JsonResponse({"deliveries": [plan for plan in plans if plan]})
    if data.get("action") == "ack" and isinstance(data.get("receipt"), str) and data.get("status") in ("sent", "blocked"):
        try:
            proof = signing.loads(data["receipt"], salt=DELIVERY_SALT, max_age=LEASE_TIME)
        except signing.BadSignature:
            return HttpResponse(status=400)
        account = TelegramAccount.objects.filter(pk=proof["id"], delivery_lease_until=proof["lease"])
        if data["status"] == "sent":
            account.update(**proof["updates"], delivery_lease_until=None)
        else:
            account.update(bot_can_write=False, **opted_out())
        return JsonResponse({"ok": True})
    return HttpResponse(status=400)
