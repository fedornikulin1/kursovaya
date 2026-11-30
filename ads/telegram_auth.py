import hashlib
import hmac
import json
from time import time
from urllib.parse import parse_qsl

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from .authentication import may_sign_in
from .models import TelegramAccount


AUTH_LIFETIME = 300
INVALID_DATA = "Не удалось подтвердить вход. Закройте приложение и откройте его из Telegram снова."
APP_DESTINATIONS = {
    "home": "ads:ad_list",
    "settings": "ads:settings",
    "inbox": "ads:inbox",
    "notifications": "ads:notifications",
    "help": "support:help",
}


def app_destination(identity):
    return reverse(APP_DESTINATIONS.get(identity.get("start_param"), APP_DESTINATIONS["home"]))


def validate_init_data(raw):
    if not settings.TELEGRAM_BOT_TOKEN or not isinstance(raw, str) or len(raw) > 8192:
        raise ValidationError(INVALID_DATA)
    try:
        pairs = parse_qsl(raw, strict_parsing=True, max_num_fields=32)
        data = dict(pairs)
        if len(pairs) != len(data):
            raise ValueError
        supplied_hash = data.pop("hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret = hmac.digest(b"WebAppData", settings.TELEGRAM_BOT_TOKEN.encode(), "sha256")
        expected_hash = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_hash, supplied_hash):
            raise ValueError
        age = time() - int(data["auth_date"])
        if age < -30 or age > AUTH_LIFETIME:
            raise ValueError
        user = json.loads(data["user"])
        telegram_id = user["id"]
        if type(telegram_id) is not int or not 0 < telegram_id < 2**52:
            raise ValueError
    except (KeyError, TypeError, ValueError, UnicodeError) as exc:
        raise ValidationError(INVALID_DATA) from exc
    identity = {"telegram_id": telegram_id, "auth_date": int(data["auth_date"])}
    if user.get("allows_write_to_pm") is True:
        identity["allows_write"] = True
    if data.get("start_param") in APP_DESTINATIONS:
        identity["start_param"] = data["start_param"]
    return identity


@transaction.atomic
def connect_account(*, user, telegram_id):
    user = get_user_model().objects.select_for_update().get(pk=user.pk)
    if not may_sign_in(user):
        raise ValidationError("Аккаунту требуется подтверждение допуска к площадке.")
    previous = TelegramAccount.objects.filter(user=user).first()
    if previous and previous.telegram_id != telegram_id:
        raise ValidationError("К этому аккаунту уже подключён другой Telegram. Отключите его в настройках.")
    try:
        with transaction.atomic():
            account, _ = TelegramAccount.objects.get_or_create(telegram_id=telegram_id, defaults={"user": user})
    except IntegrityError as exc:
        raise ValidationError("Привязка уже изменена. Откройте приложение снова.") from exc
    if account.user_id != user.pk:
        raise ValidationError("Этот Telegram уже связан с другим аккаунтом Доски.")
    return user, account
