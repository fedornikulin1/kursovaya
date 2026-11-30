import json
from time import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from config.abuse import take_request_slot
from .authentication import may_sign_in
from .models import TelegramAccount
from .telegram_auth import AUTH_LIFETIME, app_destination, connect_account, validate_init_data


@never_cache
@ensure_csrf_cookie
@require_safe
def entry(request):
    request.session["telegram_miniapp"] = True
    return render(request, "telegram/entry.html", {"telegram_gate": True})


@never_cache
@require_POST
def authenticate(request):
    if not settings.TELEGRAM_BOT_TOKEN:
        return JsonResponse({"detail": "Telegram-приложение пока готовится к запуску."}, status=503)
    wait = take_request_slot("telegram-auth", request.META.get("REMOTE_ADDR", ""), 30, 60)
    if wait:
        return JsonResponse({"detail": "Попробуйте войти чуть позже."}, status=429, headers={"Retry-After": str(wait)})
    try:
        payload = json.loads(request.body)
        identity = validate_init_data(payload.get("init_data"))
    except (ValueError, AttributeError, UnicodeError, ValidationError):
        return JsonResponse({"detail": "Не удалось подтвердить вход. Откройте приложение из Telegram заново."}, status=400)
    account = TelegramAccount.objects.select_related("user").filter(telegram_id=identity["telegram_id"]).first()
    if account:
        if not may_sign_in(account.user):
            return JsonResponse({"detail": "Доступ аккаунта к площадке не подтверждён. Обратитесь в поддержку."}, status=403)
        if request.user.is_authenticated and request.user.pk != account.user_id:
            return JsonResponse({"detail": "Выйдите из текущего аккаунта и откройте Mini App заново."}, status=409)
        if identity.get("allows_write") and not account.bot_can_write:
            TelegramAccount.objects.filter(pk=account.pk).update(bot_can_write=True)
        login(request, account.user, backend="ads.authentication.RegistrationBackend")
        request.session["telegram_link_id"] = account.pk
        request.session.pop("telegram_pending", None)
        url = app_destination(identity)
    else:
        request.session["telegram_pending"] = identity
        url = reverse("ads:telegram_connect")
    request.session["telegram_miniapp"] = True
    return JsonResponse({"url": url})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def connect(request):
    if not settings.TELEGRAM_BOT_TOKEN:
        raise Http404
    identity = request.session.get("telegram_pending")
    if not identity or time() - identity["auth_date"] > AUTH_LIFETIME:
        request.session.pop("telegram_pending", None)
        return redirect("ads:telegram_entry")
    form = None if request.user.is_authenticated else AuthenticationForm(
        request, data=request.POST if request.method == "POST" else None,
    )
    error = ""
    if request.method == "POST":
        wait = take_request_slot("telegram-connect", request.META.get("REMOTE_ADDR", ""), 15, 60)
        if wait:
            error = "Слишком много попыток. Подождите минуту и попробуйте снова."
        elif request.user.is_authenticated or form.is_valid():
            user = request.user if request.user.is_authenticated else form.get_user()
            try:
                user, account = connect_account(user=user, telegram_id=identity["telegram_id"])
            except ValidationError as exc:
                error = " ".join(exc.messages)
            else:
                if identity.get("allows_write") and not account.bot_can_write:
                    TelegramAccount.objects.filter(pk=account.pk).update(bot_can_write=True)
                login(request, user, backend="ads.authentication.RegistrationBackend")
                request.session.pop("telegram_pending", None)
                request.session["telegram_link_id"] = account.pk
                request.session["telegram_miniapp"] = True
                return redirect(app_destination(identity))
    return render(request, "telegram/entry.html", {
        "form": form, "connect_account": True, "error": error, "student_access_only": settings.STUDENT_ACCESS_ONLY,
    })


@login_required
@require_POST
@transaction.atomic
def preferences(request):
    if not settings.TELEGRAM_DELIVERY_KEY:
        raise Http404
    account = get_object_or_404(TelegramAccount.objects.select_for_update(), user=request.user)
    alerts = request.POST.get("alerts") == "on"
    reminders = request.POST.get("reminders") == "on"
    granted_in_app = request.session.get("telegram_link_id") == account.pk and request.POST.get("write_granted") == "1"
    if (alerts or reminders) and not (account.bot_can_write or granted_in_app):
        messages.error(request, "Сначала откройте чат с ботом и нажмите Start или разрешите сообщения в Mini App.")
        return redirect("ads:settings")
    now = timezone.now()
    account.bot_can_write = account.bot_can_write or granted_in_app
    account.alerts_enabled_at = (account.alerts_enabled_at or now) if alerts else None
    account.reminders_enabled_at = (account.reminders_enabled_at or now) if reminders else None
    account.delivery_lease_until = None
    account.save(update_fields=["bot_can_write", "alerts_enabled_at", "reminders_enabled_at", "delivery_lease_until"])
    messages.success(request, "Подписки Telegram сохранены.")
    return redirect("ads:settings")


@login_required
@require_POST
@transaction.atomic
def disconnect(request):
    get_user_model().objects.select_for_update().get(pk=request.user.pk)
    TelegramAccount.objects.filter(user=request.user).delete()
    if request.session.get("telegram_link_id"):
        logout(request)
        request.session["telegram_miniapp"] = True
        return redirect("ads:telegram_entry")
    messages.success(request, "Вход через Telegram отключён.")
    return redirect("ads:settings")


@require_safe
def preview(request):
    if not settings.DEBUG:
        raise Http404
    request.session["telegram_miniapp"] = True
    return redirect("ads:ad_list")


@require_POST
def exit_preview(request):
    request.session.pop("telegram_miniapp", None)
    return redirect("ads:ad_list")
