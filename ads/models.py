"""Domain models shared by the web interface and API v1."""

import uuid
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from .validators import validate_image


def image_path(instance, filename):
    # Neutral path: advertising filters may block image URLs containing /ads/.
    return f"listings/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def profile_image_path(instance, filename):
    return f"profiles/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


def shop_image_path(instance, filename):
    return f"shops/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    dormitory = models.ForeignKey("campus.Dormitory", verbose_name="Общежитие", null=True, blank=True, on_delete=models.SET_NULL, related_name="residents")
    bio = models.TextField("О себе", max_length=1000, blank=True)
    avatar = models.ImageField(
        "Аватарка", upload_to=profile_image_path, blank=True, validators=[validate_image]
    )
    cover = models.ImageField(
        "Обложка профиля", upload_to=profile_image_path, blank=True, validators=[validate_image]
    )
    faculty = models.CharField("Институт / факультет", max_length=150, blank=True)
    group = models.CharField("Учебная группа", max_length=50, blank=True)
    role = models.CharField(
        "Статус",
        max_length=15,
        choices=[("student", "Студент"), ("staff", "Сотрудник")],
        default="student",
    )
    phone = models.CharField(
        "Телефон",
        max_length=16,
        blank=True,
        validators=[
            RegexValidator(
                r"^\+?[0-9]{7,15}$", "Введите номер без пробелов, например +79991234567."
            )
        ],
    )
    show_phone = models.BooleanField("Разрешить звонки по моим объявлениям", default=False)
    reduce_motion = models.BooleanField("Уменьшить анимации", default=False)
    telegram = models.CharField(
        "Telegram",
        max_length=32,
        blank=True,
        validators=[
            RegexValidator(
                r"^[A-Za-z0-9_]{5,32}$", "Укажите имя Telegram без @, от 5 до 32 символов."
            )
        ],
    )

    def __str__(self):
        return self.user.username


class EmailConfirmation(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_confirmation")
    code_hash = models.CharField(max_length=256)
    created_at = models.DateTimeField(default=timezone.now)
    attempts = models.PositiveSmallIntegerField(default=0)


class FoodShop(models.Model):
    class Theme(models.TextChoices):
        HONEY = "honey", "Медовая"
        BLUE = "blue", "Синяя"
        MINT = "mint", "Мятная"

    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="food_shop",
        verbose_name="Владелец",
    )
    title = models.CharField("Название лавки", max_length=55)
    description = models.TextField("О лавке", max_length=250, blank=True)
    dormitory = models.ForeignKey(
        "campus.Dormitory", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="food_shops", verbose_name="Общежитие",
    )
    theme = models.CharField("Цвет витрины", max_length=8, choices=Theme.choices, default=Theme.HONEY)
    cover = models.ImageField("Фото лавки", upload_to=shop_image_path, blank=True, validators=[validate_image])
    is_open = models.BooleanField("Показывать лавку покупателям", default=True)
    moderation_hidden = models.BooleanField("Скрыта модератором", default=False)

    class Meta:
        verbose_name = "Лавка"
        verbose_name_plural = "Лавки"

    @property
    def is_public(self):
        return self.is_open and not self.moderation_hidden

    def get_absolute_url(self):
        return reverse("ads:food_shop", args=[self.pk])

    def __str__(self):
        return self.title


class FoodShopEngagement(models.Model):
    shop = models.ForeignKey(FoodShop, on_delete=models.CASCADE, related_name="engagements")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    viewed = models.BooleanField(default=False)
    liked = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["shop", "user"], name="unique_food_shop_engagement")]


class Category(models.Model):
    name = models.CharField("Название", max_length=100, unique=True)
    icon = models.CharField("Иконка", max_length=24, default="grid")
    sort_order = models.PositiveSmallIntegerField("Порядок", default=0)
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        verbose_name = "Категория"
        verbose_name_plural = "Категории"
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class Ad(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Черновик"
        ACTIVE = "active", "Опубликовано"
        CLOSED = "closed", "Закрыто"
        ARCHIVED = "archived", "В архиве"

    class Kind(models.TextChoices):
        SELL = "sell", "Продам"
        BUY = "buy", "Куплю"
        SERVICE = "service", "Услуга"
        ROOMMATE = "roommate", "Ищу соседа"
        EXCHANGE = "exchange", "Обменяю"
        GIVE = "give", "Отдам бесплатно"
        LEND = "lend", "Дам на время"

    class PriceType(models.TextChoices):
        FIXED = "fixed", "Фиксированная"
        FREE = "free", "Бесплатно"
        NEGOTIABLE = "negotiable", "Договорная"

    title = models.CharField("Название", max_length=200)
    description = models.TextField("Описание", max_length=10000)
    price = models.DecimalField(
        "Цена",
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0)],
    )
    price_type = models.CharField(
        "Формат цены", max_length=15, choices=PriceType.choices, default=PriceType.FIXED
    )
    kind = models.CharField(
        "Тип объявления", max_length=15, choices=Kind.choices, default=Kind.SELL
    )
    status = models.CharField(
        "Статус", max_length=15, choices=Status.choices, default=Status.ACTIVE
    )
    image = models.ImageField(
        "Обложка", upload_to=image_path, blank=True, validators=[validate_image]
    )
    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="ads", verbose_name="Категория"
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ads", verbose_name="Автор"
    )
    location = models.CharField("Место встречи", max_length=150, default="Кампус СВФУ")
    dormitory = models.ForeignKey("campus.Dormitory", verbose_name="Общежитие", null=True, blank=True, on_delete=models.SET_NULL, related_name="ads")
    condition = models.CharField(
        "Состояние",
        max_length=15,
        choices=[("new", "Новое"), ("used", "Б/у"), ("na", "Не применимо")],
        default="used",
    )
    contact_info = models.CharField("Дополнительные контакты", max_length=200, blank=True)
    is_study = models.BooleanField("Для учебного обмена", default=False)
    subject = models.CharField("Предмет", max_length=120, blank=True)
    course = models.PositiveSmallIntegerField(
        "Курс", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(6)]
    )
    semester = models.PositiveSmallIntegerField(
        "Семестр", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    campus_place = models.ForeignKey(
        "campus.CampusPlace",
        verbose_name="Место в кампусе",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ads",
    )
    available_from = models.DateTimeField("Можно забрать с", null=True, blank=True)
    available_until = models.DateTimeField("Можно забрать до", null=True, blank=True)
    exchange_for = models.CharField("На что обменяю", max_length=200, blank=True)
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Изменено", auto_now=True)
    published_at = models.DateTimeField(null=True, editable=False, db_index=True)
    availability_reviewed_at = models.DateTimeField(null=True, blank=True, editable=False)
    moderation_hidden = models.BooleanField("Скрыто модератором", default=False)

    class Meta:
        verbose_name = "Объявление"
        verbose_name_plural = "Объявления"
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["status", "category", "-created_at"]),
            models.Index(fields=["status", "price"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(price__isnull=True) | Q(price__gte=0), name="ad_price_nonnegative"
            ),
            models.CheckConstraint(
                condition=Q(moderation_hidden=False) | ~Q(status="active"),
                name="ad_hidden_from_publication",
            ),
            models.CheckConstraint(
                condition=(
                    Q(price_type="fixed", price__isnull=False, price__gte=0)
                    | Q(price_type="free", price__isnull=False, price=0)
                    | Q(price_type="negotiable", price__isnull=True)
                ),
                name="ad_price_matches_type",
            ),
        ]

    def save(self, *args, update_fields=None, **kwargs):
        if self.status == self.Status.ACTIVE and self.published_at is None and (
            update_fields is None or "status" in update_fields
        ):
            self.published_at = timezone.now()
            if update_fields is not None:
                update_fields = {*update_fields, "published_at"}
        return super().save(*args, update_fields=update_fields, **kwargs)

    def clean(self):
        super().clean()
        from campus.models import validate_window
        from config.content_moderation import validate_listing_text

        if self.status == self.Status.ACTIVE:
            if self.moderation_hidden:
                raise ValidationError({"status": "Объявление скрыто модератором. Восстановить его может сотрудник площадки."})
            validate_listing_text(self.title, self.description, self.exchange_for)
        validate_window(self.available_from, self.available_until)
        if self.is_study and not self.subject.strip():
            raise ValidationError({"subject": "Для учебного обмена укажите предмет."})
        if self.kind in (self.Kind.EXCHANGE, self.Kind.GIVE, self.Kind.LEND):
            self.price_type = self.PriceType.FREE
        if self.campus_place_id:
            self.location = self.campus_place.name
        if self.price_type == self.PriceType.FREE:
            self.price = 0
        elif self.price_type == self.PriceType.NEGOTIABLE:
            self.price = None
        elif self.price is None:
            raise ValidationError({"price": "Укажите цену или выберите другой формат цены."})

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("ads:ad_detail", kwargs={"pk": self.pk})

    @property
    def price_label(self):
        if self.kind == self.Kind.EXCHANGE:
            return "Обмен"
        if self.kind == self.Kind.LEND:
            return "На время · бесплатно"
        if self.price_type == self.PriceType.FREE:
            return "Бесплатно"
        if self.price_type == self.PriceType.NEGOTIABLE:
            return "Договорная"
        return f"{self.price:,.0f} ₽".replace(",", " ")

    @property
    def cover(self):
        return self.image or (self.images.all()[0].image if self.images.all() else None)


class AdImage(models.Model):
    ad = models.ForeignKey(Ad, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField("Фотография", upload_to=image_path, validators=[validate_image])
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "pk"]


class Favorite(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="favorites"
    )
    ad = models.ForeignKey(Ad, on_delete=models.CASCADE, related_name="favorited_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "ad"], name="unique_favorite")]


class SavedSearch(models.Model):
    MAX_QUERY_LENGTH = 1800

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="saved_searches"
    )
    query_string = models.CharField(max_length=MAX_QUERY_LENGTH)
    label = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["user", "query_string"], name="unique_saved_search")
        ]


class Notification(models.Model):
    class Kind(models.TextChoices):
        SEARCH = "search", "Сохранённый поиск"
        OFFER = "offer", "Отклик на запрос"
        REPORT = "report", "Модерация"
        AVAILABILITY = "available", "Актуальность объявления"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="board_notifications")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    listing = models.ForeignKey(Ad, null=True, on_delete=models.CASCADE)
    message = models.OneToOneField("Message", null=True, on_delete=models.CASCADE)
    ticket = models.OneToOneField("support.SupportTicket", null=True, on_delete=models.CASCADE)
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["user", "read_at", "-created_at"])]
        constraints = [
            models.UniqueConstraint(fields=["user", "listing", "kind"], name="one_notification_per_listing_kind"),
            models.CheckConstraint(
                condition=(
                    Q(kind__in=["search", "available"], listing__isnull=False, message__isnull=True, ticket__isnull=True)
                    | Q(kind="offer", listing__isnull=True, message__isnull=False, ticket__isnull=True)
                    | Q(kind="report", listing__isnull=True, message__isnull=True, ticket__isnull=False)
                ),
                name="notification_has_matching_target",
            ),
        ]

    @property
    def title(self):
        if self.kind == self.Kind.SEARCH:
            return self.listing.title
        if self.kind == self.Kind.AVAILABILITY:
            return "Вещь ещё доступна?"
        if self.kind == self.Kind.OFFER:
            return "На ваш запрос откликнулись"
        return "По вашей жалобе принято решение"

    def get_absolute_url(self):
        if self.kind in {self.Kind.SEARCH, self.Kind.AVAILABILITY}:
            return reverse("ads:ad_detail", args=[self.listing_id])
        if self.kind == self.Kind.OFFER:
            return reverse("ads:conversation", args=[self.message.response_id])
        return reverse("support:ticket", args=[self.ticket_id])


class TelegramAccount(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="telegram_account")
    telegram_id = models.PositiveBigIntegerField(unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    bot_can_write = models.BooleanField(default=False)
    alerts_enabled_at = models.DateTimeField(null=True, blank=True)
    reminders_enabled_at = models.DateTimeField(null=True, blank=True)
    alerted_message_id = models.PositiveBigIntegerField(default=0)
    alerted_notification_id = models.PositiveBigIntegerField(default=0)
    reminded_at = models.DateTimeField(null=True, blank=True)
    delivery_checked_at = models.DateTimeField(null=True, blank=True)
    delivery_lease_until = models.DateTimeField(null=True, blank=True)
    bot_state = models.JSONField(default=dict, blank=True)
    last_bot_message = models.PositiveBigIntegerField(default=0)


class Response(models.Model):
    """A conversation about a listing, or a direct conversation between two users.

    text/reply retain the original data; migration copies them into Message rows.
    New messages are written only to Message.
    """

    ad = models.ForeignKey(Ad, on_delete=models.CASCADE, related_name="responses", null=True, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="responses"
    )
    direct_peer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="direct_responses",
        null=True,
        blank=True,
    )
    text = models.TextField("Первый отклик (архив)", blank=True)
    reply = models.TextField("Ответ (архив)", blank=True)
    is_accepted = models.BooleanField("Отклик принят", default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["ad", "user"], name="unique_ad_conversation"),
            models.UniqueConstraint(
                fields=["user", "direct_peer"],
                condition=Q(ad__isnull=True),
                name="unique_direct_conversation",
            ),
            models.CheckConstraint(
                condition=Q(ad__isnull=False, direct_peer__isnull=True)
                | Q(
                    ad__isnull=True,
                    direct_peer__isnull=False,
                    user_id__lt=F("direct_peer_id"),
                    is_accepted=False,
                ),
                name="response_participant_shape",
            ),
        ]

    @property
    def participant_ids(self):
        return self.user_id, self.ad.author_id if self.ad_id else self.direct_peer_id

    def other_participant(self, viewer):
        if self.user_id != viewer.pk:
            return self.user
        return self.ad.author if self.ad_id else self.direct_peer

    def __str__(self):
        return f"{self.user} → {self.ad if self.ad_id else self.direct_peer}"


class Message(models.Model):
    response = models.ForeignKey(Response, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sent_messages"
    )
    text = models.TextField("Сообщение", max_length=4000)
    offered_ad = models.ForeignKey(
        Ad, verbose_name="Предложенное объявление", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    wanted_request = models.ForeignKey(
        "campus.CampusMessage", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    meeting = models.OneToOneField(
        "campus.Meeting", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField("Прочитано", null=True, blank=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["response", "created_at"])]


class Review(models.Model):
    to_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reviews_received",
        verbose_name="Кому",
    )
    from_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reviews_given",
        verbose_name="От кого",
    )
    response = models.ForeignKey(
        Response, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviews"
    )
    rating = models.PositiveSmallIntegerField(
        "Оценка",
        choices=[(i, str(i)) for i in range(1, 6)],
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    text = models.TextField("Отзыв", max_length=2000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Отзыв"
        verbose_name_plural = "Отзывы"
        # Preserve the existing policy and all historic reviews.
        constraints = [
            models.UniqueConstraint(fields=["to_user", "from_user"], name="unique_user_review"),
            models.CheckConstraint(
                condition=Q(rating__gte=1, rating__lte=5), name="review_rating_1_5"
            ),
            models.CheckConstraint(condition=~Q(to_user=F("from_user")), name="review_not_self"),
        ]

    def __str__(self):
        return f"{self.from_user} → {self.to_user}: {self.rating}"
