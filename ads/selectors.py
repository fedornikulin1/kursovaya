"""Reusable database queries; the API and website see the same catalogue."""

from django.db.models import Count, Exists, IntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.conf import settings
from django.contrib.auth import get_user_model
from .authentication import APPROVED_STUDENTS
from .models import Ad, Favorite, FoodShop, Message, Response

FOOD_CATEGORY = "Продукты"
FOOD_SHOP_KINDS = (Ad.Kind.SELL, Ad.Kind.GIVE, Ad.Kind.EXCHANGE)


def catalogue(user=None, *, include_own_hidden=False):
    visibility = Q(moderation_hidden=False)
    if include_own_hidden and user and user.is_authenticated:
        visibility |= Q(author=user)
    queryset = Ad.objects.filter(visibility, author__is_active=True).select_related(
        "category", "author", "dormitory"
    ).prefetch_related("images")
    if settings.STUDENT_ACCESS_ONLY:
        admitted = get_user_model().objects.filter(
            groups__name=APPROVED_STUDENTS
        ).values("pk")
        queryset = queryset.filter(Q(author__is_superuser=True) | Q(author_id__in=admitted))
    if user is not None and user.is_authenticated:
        queryset = queryset.annotate(
            is_favorite=Exists(Favorite.objects.filter(user=user, ad_id=OuterRef("pk")))
        )
    return queryset


def visible_ads(user):
    condition = Q(status=Ad.Status.ACTIVE)
    if user.is_authenticated:
        condition |= Q(author=user)
    return catalogue(user, include_own_hidden=True).filter(condition)


def food_shop_products(user=None):
    return catalogue(user).filter(
        status=Ad.Status.ACTIVE, category__name=FOOD_CATEGORY, category__is_active=True,
        kind__in=FOOD_SHOP_KINDS,
    )


def public_food_shops(query=""):
    products = food_shop_products().filter(author_id=OuterRef("owner_id"))
    product_count = products.order_by().values("author_id").annotate(total=Count("pk")).values("total")
    shops = (
        FoodShop.objects.filter(is_open=True, moderation_hidden=False)
        .select_related("owner", "dormitory")
        .filter(Exists(products))
        .annotate(
            product_count=Subquery(product_count),
            viewer_count=Count("engagements", filter=Q(engagements__viewed=True)),
            like_count=Count("engagements", filter=Q(engagements__liked=True)),
        )
    )
    if query:
        products = products.filter(title__search_lower__contains=query)
        shops = shops.filter(
            Q(title__search_lower__contains=query) | Q(description__search_lower__contains=query) | Exists(products)
        )
    return shops.annotate(min_price=Subquery(
        products.filter(price__isnull=False).exclude(kind=Ad.Kind.EXCHANGE).order_by("price", "pk").values("price")[:1],
    ))


def hero_picks(user, limit=6):
    """A small, varied set of real published listings, without duplicate covers."""
    candidates = list(
        catalogue(user)
        .filter(status=Ad.Status.ACTIVE)
        .exclude(image="")
        .order_by("-created_at", "-pk")[:80]
    )
    result, images, categories = [], set(), set()
    for varied in (True, False):
        for ad in candidates:
            if ad.image.name in images or (varied and ad.category_id in categories):
                continue
            result.append(ad)
            images.add(ad.image.name)
            categories.add(ad.category_id)
            if len(result) == limit:
                return result
    return result


def conversations(user, *, include_direct=False):
    participants = Q(user=user) | Q(ad__author=user)
    if include_direct:
        participants |= Q(direct_peer=user)
    else:
        participants &= Q(ad__isnull=False)
    latest = Message.objects.filter(response_id=OuterRef("pk")).order_by("-created_at", "-pk")
    unread = (
        Message.objects.filter(response_id=OuterRef("pk"), read_at__isnull=True)
        .exclude(sender=user)
        .values("response_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return (
        Response.objects.filter(participants)
        .select_related("ad", "ad__author", "user", "direct_peer")
        .prefetch_related("ad__images")
        .annotate(
            last_message_text=Subquery(latest.values("text")[:1]),
            last_sender_id=Subquery(latest.values("sender_id")[:1]),
            last_message_at=Subquery(latest.values("created_at")[:1]),
            unread_count=Coalesce(Subquery(unread, output_field=IntegerField()), Value(0)),
        )
    )
