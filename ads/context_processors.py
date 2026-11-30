from django.db.models import Q
from django.conf import settings
from .models import Message
from .notifications import visible_notifications
from .phones import display_phone
from .services import profile_for


def navigation(request):
    unread = 0
    unread_updates = 0
    profile = None
    if request.user.is_authenticated:
        unread_updates = visible_notifications(request.user).filter(read_at__isnull=True).count()
        profile = profile_for(request.user)
        unread = (
            Message.objects.filter(
                Q(response__user=request.user)
                | Q(response__ad__author=request.user)
                | Q(response__direct_peer=request.user),
                read_at__isnull=True,
            )
            .exclude(sender=request.user)
            .count()
        )
    return {
        "site_contacts": {
            "phone": settings.SITE_CONTACT_PHONE,
            "phone_label": display_phone(settings.SITE_CONTACT_PHONE),
            "email": settings.SITE_CONTACT_EMAIL,
            "address": settings.SITE_CONTACT_ADDRESS,
        },
        "telegram_miniapp": bool(request.session.get("telegram_miniapp")),
        "telegram_enabled": bool(settings.TELEGRAM_BOT_TOKEN),
        "telegram_delivery_enabled": bool(settings.TELEGRAM_DELIVERY_KEY and settings.TELEGRAM_BOT_USERNAME),
        "telegram_bot_username": settings.TELEGRAM_BOT_USERNAME,
        "photo_upload_limit_kib": settings.PHOTO_UPLOAD_LIMIT_KIB,
        "telegram_preview_available": settings.DEBUG,
        "unread_messages": unread,
        "unread_board_notifications": unread_updates,
        "account_profile": profile,
        "reduce_motion": bool(profile and profile.reduce_motion),
    }
