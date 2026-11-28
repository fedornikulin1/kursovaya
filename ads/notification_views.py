from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_safe

from .models import Ad, Notification
from .notifications import listings_due_for_review, sync_notifications, visible_notifications
from .services import listing_has_live_meeting


@login_required
@never_cache
@require_safe
def inbox(request):
    sync_notifications(request.user)
    entries = visible_notifications(request.user).select_related("listing__dormitory")
    page = Paginator(entries, 25).get_page(request.GET.get("page"))
    return render(request, "ads/notifications.html", {"page_obj": page})


@login_required
@never_cache
@require_safe
def count(request):
    if request.method == "GET":
        sync_notifications(request.user)
    unread = visible_notifications(request.user).filter(read_at__isnull=True).count()
    return JsonResponse({"unread": unread})


@login_required
@never_cache
@require_safe
def preview(request):
    if request.method == "GET":
        sync_notifications(request.user)
    entries = visible_notifications(request.user).select_related("listing__dormitory")
    return JsonResponse({
        "unread": entries.filter(read_at__isnull=True).count(),
        "html": render_to_string("ads/notification_items.html", {"items": entries[:7]}, request=request),
    })


@login_required
@never_cache
@require_POST
def open_notification(request, pk):
    entries = visible_notifications(request.user)
    item = get_object_or_404(entries.select_related("message"), pk=pk)
    entries.filter(pk=item.pk, read_at__isnull=True).update(read_at=timezone.now())
    return redirect(item.get_absolute_url())


@login_required
@never_cache
@require_POST
def read_all(request):
    sync_notifications(request.user)
    Notification.objects.filter(user=request.user, read_at__isnull=True).update(read_at=timezone.now())
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"message": "Все уведомления отмечены прочитанными."})
    return redirect("ads:notifications")


@login_required
@require_POST
def review_listing(request, pk):
    action = request.POST.get("action")
    if action not in {"renew", "archive"}:
        return HttpResponseBadRequest("Выберите действие для объявления.")

    reminders = Notification.objects.filter(user=request.user, kind=Notification.Kind.AVAILABILITY)
    reminder = get_object_or_404(reminders, pk=pk)
    with transaction.atomic():
        listing = listings_due_for_review(request.user).select_for_update().filter(pk=reminder.listing_id).first()
        if not listing or not reminders.filter(pk=pk).exists():
            return review_result(request, "Актуальность этого объявления уже проверена.", messages.INFO)
        if action == "archive" and listing_has_live_meeting(listing):
            return review_result(
                request, "Сначала завершите передачу или отмените встречу, чтобы убрать объявление в архив.",
                messages.ERROR,
            )

        listing.availability_reviewed_at = timezone.now()
        fields = ["availability_reviewed_at"]
        if action == "archive":
            listing.status = Ad.Status.ARCHIVED
            fields.extend(["status", "updated_at"])
        listing.save(update_fields=fields)
        reminders.filter(pk=pk).delete()

    message = "Объявление перенесено в архив." if action == "archive" else "Готово. Спросим об актуальности через 30 дней."
    return review_result(request, message, messages.SUCCESS)


def review_result(request, message, level):
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"message": message}, status=409 if level == messages.ERROR else 200)
    messages.add_message(request, level, message)
    return redirect("ads:notifications")
