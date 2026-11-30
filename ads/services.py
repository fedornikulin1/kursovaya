"""Business rules shared by HTML views and API endpoints."""

from io import BytesIO

from PIL import Image, ImageOps
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import Ad, AdImage, FoodShop, FoodShopEngagement, Message, Notification, Response, Review, UserProfile
from .validators import MAX_IMAGES, validate_image, validate_photo_batch


def profile_for(user):
    return UserProfile.objects.get_or_create(user=user)[0]


def normalized_image(upload, *, max_size=(2000, 2000)):
    """Re-encode uploads: remove metadata, normalize orientation and cap dimensions."""
    validate_image(upload)
    upload.seek(0)
    with Image.open(upload) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail(max_size)
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=86, optimize=True)
    return ContentFile(buffer.getvalue(), name="photo.jpg")


@transaction.atomic
def save_food_shop(*, owner, changes):
    changes = dict(changes)
    has_cover_change = "cover" in changes
    cover = changes.pop("cover", None)
    validate_photo_batch((cover,))
    shop, created = FoodShop.objects.select_for_update().get_or_create(owner=owner, defaults=changes)
    for name, value in changes.items():
        setattr(shop, name, value)
    if has_cover_change:
        previous = shop.cover
        if previous:
            transaction.on_commit(lambda: previous.storage.delete(previous.name), robust=True)
        shop.cover = normalized_image(cover, max_size=(1440, 900)) if cover else ""
        changes["cover"] = shop.cover
    if not created or has_cover_change:
        shop.save(update_fields=changes.keys())
    return shop


def record_food_shop_view(shop, user):
    engagement, created = FoodShopEngagement.objects.get_or_create(
        shop=shop, user=user, defaults={"viewed": True},
    )
    if not created and not engagement.viewed:
        FoodShopEngagement.objects.filter(pk=engagement.pk).update(viewed=True)


@transaction.atomic
def save_profile(profile, *, changes, user_changes):
    changes = dict(changes)
    try:
        validate_photo_batch((changes.get("avatar"), changes.get("cover")))
    except ValidationError as exc:
        raise ValidationError({"__all__": exc.messages}) from exc
    for name, max_size in (("avatar", (640, 640)), ("cover", (1920, 1080))):
        if name in changes and changes[name]:
            try:
                changes[name] = normalized_image(changes[name], max_size=max_size)
            except ValidationError as exc:
                raise ValidationError({name: exc.messages}) from exc
            except (OSError, ValueError) as exc:
                raise ValidationError({name: "Не удалось прочитать изображение."}) from exc

    current = UserProfile.objects.select_for_update().get(pk=profile.pk)
    for name in {"avatar", "cover"}.intersection(changes):
        previous = getattr(current, name)
        if previous:
            transaction.on_commit(
                lambda storage=previous.storage, path=previous.name: storage.delete(path),
                robust=True,
            )
        changes[name] = changes[name] or ""

    for name, value in changes.items():
        setattr(current, name, value)
    if changes:
        current.save(update_fields=changes.keys())
    if user_changes:
        user = current.user
        for name, value in user_changes.items():
            setattr(user, name, value)
        user.save(update_fields=user_changes.keys())
    return current


def listing_has_live_meeting(ad):
    from campus.models import Meeting

    return ad.meetings.filter(
        Q(status=Meeting.Status.CONFIRMED, ends_at__gt=timezone.now())
        | Q(status__in=[Meeting.Status.TRANSFERRED, Meeting.Status.ON_LOAN, Meeting.Status.RETURN_PENDING])
    ).exists()


@transaction.atomic
def save_ad(*, ad, author, photos=(), delete_photos=()):
    if ad.pk and ad.author_id != author.pk:
        raise PermissionDenied("Изменять объявление может только автор.")
    if ad.pk:
        current = Ad.objects.select_for_update().get(pk=ad.pk)
        ad.moderation_hidden = current.moderation_hidden
        ad.published_at = current.published_at
        ad.availability_reviewed_at = current.availability_reviewed_at
        if any(
            getattr(ad, field) != getattr(current, field)
            for field in ("kind", "status", "available_from", "available_until", "campus_place_id")
        ) and listing_has_live_meeting(current):
            raise ValidationError(
                "Сначала завершите передачу или отмените встречу, прежде чем менять способ передачи, место, время или статус объявления."
            )
    ad.author = author
    delete_ids = {photo.pk if isinstance(photo, AdImage) else int(photo) for photo in delete_photos}
    owned_ids = (
        set(ad.images.filter(pk__in=delete_ids).values_list("pk", flat=True)) if ad.pk else set()
    )
    if owned_ids != delete_ids:
        raise PermissionDenied("Удалять можно только фотографии этого объявления.")
    existing_count = (ad.images.count() if ad.pk else 0) - len(delete_ids)
    if existing_count + bool(ad.image) + len(photos) > MAX_IMAGES:
        raise ValidationError(f"Можно загрузить не больше {MAX_IMAGES} фотографий.")
    new_cover = ad.image and not ad.image._committed
    validate_photo_batch([ad.image if new_cover else None, *photos])
    for upload in photos:
        validate_image(upload)
    if new_cover:
        ad.image = normalized_image(ad.image)
    ad.full_clean()
    ad.save()
    ad.images.filter(pk__in=delete_ids).delete()
    next_position = max(ad.images.values_list("position", flat=True), default=-1) + 1
    for index, upload in enumerate(photos, start=next_position):
        AdImage.objects.create(ad=ad, image=normalized_image(upload), position=index)
    return ad


@transaction.atomic
def start_conversation(*, ad, user, text):
    ad = Ad.objects.select_for_update().get(pk=ad.pk)
    if ad.author_id == user.pk:
        raise ValidationError("Это ваше объявление.")
    if ad.status != Ad.Status.ACTIVE or not ad.author.is_active:
        raise ValidationError("Объявление уже закрыто.")
    conversation, _ = Response.objects.get_or_create(ad=ad, user=user)
    send_message(conversation=conversation, sender=user, text=text)
    return conversation


def direct_pair(user, recipient):
    first_id, second_id = sorted((user.pk, recipient.pk))
    return {"user_id": first_id, "direct_peer_id": second_id}


@transaction.atomic
def start_direct_conversation(*, user, recipient, text, offered_ad=None, wanted_request=None):
    if user.pk == recipient.pk:
        raise ValidationError("Нельзя написать самому себе.")
    conversation, _ = Response.objects.get_or_create(ad=None, **direct_pair(user, recipient))
    message = send_message(
        conversation=conversation, sender=user, text=text, offered_ad=offered_ad,
        wanted_request=wanted_request,
    )
    if wanted_request is not None:
        Notification.objects.create(user=recipient, kind=Notification.Kind.OFFER, message=message)
    return conversation


@transaction.atomic
def delete_ad(*, ad, user):
    ad = Ad.objects.select_for_update().get(pk=ad.pk)
    if ad.author_id != user.pk:
        raise PermissionDenied
    from campus.models import Meeting
    from campus.services import expire_meetings

    expire_meetings(ad)
    if ad.meetings.filter(status__in=Meeting.LIVE).exists():
        raise ValidationError(
            "Сначала завершите передачу или отмените встречу. Во время брони и временной передачи удалить объявление нельзя."
        )
    ad.delete()


@transaction.atomic
def send_message(*, conversation, sender, text, offered_ad=None, wanted_request=None, meeting=None):
    if sender.pk not in conversation.participant_ids:
        raise PermissionDenied("Этот диалог вам недоступен.")
    text = text.strip()
    if not text or len(text) > 4000:
        raise ValidationError("Сообщение должно содержать от 1 до 4000 символов.")
    if offered_ad is not None:
        offered_ad = Ad.objects.select_for_update().filter(
            pk=offered_ad.pk, author=sender, status=Ad.Status.ACTIVE,
        ).first()
        if offered_ad is None:
            raise ValidationError("Выберите своё опубликованное объявление.")
    message = Message.objects.create(
        response=conversation, sender=sender, text=text, offered_ad=offered_ad,
        wanted_request=wanted_request, meeting=meeting,
    )
    Response.objects.filter(pk=conversation.pk).update(updated_at=timezone.now())
    return message


def mark_read(conversation, user):
    if user.pk not in conversation.participant_ids:
        raise PermissionDenied
    conversation.messages.filter(read_at__isnull=True).exclude(sender=user).update(
        read_at=timezone.now()
    )
    Notification.objects.filter(
        user=user, message__response=conversation, read_at__isnull=True,
    ).update(read_at=timezone.now())


@transaction.atomic
def create_review(*, author, recipient, rating, text=""):
    if author.pk == recipient.pk:
        raise ValidationError("Нельзя оставить отзыв самому себе.")
    # Serialize review creation for a recipient to make the duplicate check reliable.
    type(recipient).objects.select_for_update().get(pk=recipient.pk)
    if Review.objects.filter(from_user=author, to_user=recipient).exists():
        raise ValidationError("Вы уже оставили отзыв этому пользователю.")
    from django.db.models import Q

    interaction = (
        Response.objects.filter(is_accepted=True)
        .filter(Q(user=author, ad__author=recipient) | Q(user=recipient, ad__author=author))
        .first()
    )
    if not interaction:
        raise ValidationError("Отзыв доступен после принятия отклика автором объявления.")
    review = Review(
        from_user=author, to_user=recipient, response=interaction, rating=rating, text=text
    )
    review.full_clean()
    review.save()
    return review
