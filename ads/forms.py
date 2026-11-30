"""Validated forms used by the server-rendered website."""

from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from .models import Ad, AdImage, Category, FoodShop, Review, UserProfile
from .phones import display_phone, normalize_phone
from .services import save_profile
from .validators import MAX_IMAGES, validate_image

User = get_user_model()


class FoodShopForm(forms.ModelForm):
    class Meta:
        model = FoodShop
        fields = ["title", "description", "dormitory", "theme", "cover", "is_open"]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "Например, Чайная на восьмом"}),
            "description": forms.Textarea(attrs={"rows": 3, "placeholder": "Что у вас можно взять?"}),
            "dormitory": forms.Select(attrs={"data-pretty-select": ""}),
            "theme": forms.Select(attrs={"data-pretty-select": ""}),
            "cover": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }
        help_texts = {
            "cover": "JPEG, PNG или WebP. Лучше всего подойдёт широкое фото.",
            "is_open": "На паузе витрина скрыта, а объявления остаются в каталоге.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from campus.models import Dormitory

        self.fields["dormitory"].queryset = Dormitory.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.dormitory_id)
        )
        self.fields["dormitory"].empty_label = "Без общежития"

    def clean(self):
        from config.content_moderation import validate_listing_text

        data = super().clean()
        try:
            validate_listing_text(data.get("title", ""), data.get("description", ""), location="лавке")
        except ValidationError as exc:
            for field, errors in exc.error_dict.items():
                self.add_error(field, errors)
        return data


class QuickFoodProductForm(forms.Form):
    title = forms.CharField(label="Название товара", max_length=200, widget=forms.TextInput(attrs={"placeholder": "Например, шоколад с фундуком, 90 г"}))
    price = forms.DecimalField(label="Цена, ₽", min_value=0, max_digits=10, decimal_places=2, help_text="Укажите 0, если отдаёте бесплатно.")
    image = forms.ImageField(label="Фото товара", required=False, validators=[validate_image], widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}))
    description = forms.CharField(label="Описание", required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Вес, вкус или когда можно забрать"}))


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleImageField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        if not data:
            return []
        values = data if isinstance(data, (list, tuple)) else [data]
        result = []
        for value in values:
            try:
                cleaned = super().clean(value, initial)
                validate_image(cleaned)
            except forms.ValidationError as exc:
                raise forms.ValidationError(
                    [f"{value.name}: {message}" for message in exc.messages]
                ) from exc
            result.append(cleaned)
        return result


class RegisterForm(UserCreationForm):
    email = forms.EmailField(label="Электронная почта")
    first_name = forms.CharField(label="Имя", max_length=150)
    dormitory = forms.ModelChoiceField(label="Общежитие", queryset=None, required=False, empty_label="Не в общежитии")

    class Meta(UserCreationForm.Meta):
        fields = ("username", "first_name", "email", "dormitory", "password1", "password2")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from campus.models import Dormitory
        self.fields["dormitory"].queryset = Dormitory.objects.filter(is_active=True)

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Эта почта уже используется.")
        return email

    @transaction.atomic
    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_active = not settings.EMAIL_VERIFICATION_REQUIRED
        if commit:
            from .email_verification import send_confirmation
            user.save()
            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.dormitory = self.cleaned_data.get("dormitory")
            profile.save(update_fields=["dormitory"])
            if settings.EMAIL_VERIFICATION_REQUIRED:
                send_confirmation(user)
        return user


class AdForm(forms.ModelForm):
    STUDY_FIELDS = ("subject", "course", "semester", "exchange_for")
    progress_steps = (
        ("Название", ("title",), False),
        ("Тип объявления", ("kind",), False),
        ("Категория", ("category",), False),
        ("Описание", ("description",), False),
        ("Общежитие", ("dormitory",), True),
        ("Цена", ("price_type", "price"), False),
        ("Состояние", ("condition",), False),
        ("Контакты", ("contact_info",), True),
        ("Статус", ("status",), False),
        ("Фотографии", ("photos",), True),
    )

    @property
    def main_fields(self):
        return [
            self[name]
            for name in self.fields
            if name not in (*self.STUDY_FIELDS, "is_study", "image", "photos", "delete_photos")
        ]

    @property
    def study_fields(self):
        return [self[name] for name in self.STUDY_FIELDS]

    delete_photos = forms.ModelMultipleChoiceField(queryset=AdImage.objects.none(), required=False)
    photos = MultipleImageField(
        label="Дополнительные фотографии",
        required=False,
        help_text="JPEG, PNG или WebP, до 5 МБ каждая. Всего до 8 фотографий.",
    )

    class Meta:
        model = Ad
        fields = [
            "title",
            "kind",
            "category",
            "description",
            "dormitory",
            "price_type",
            "price",
            "condition",
            "image",
            "contact_info",
            "status",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 6}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["delete_photos"].queryset = (
            self.instance.images.all() if self.instance.pk else AdImage.objects.none()
        )
        categories = Category.objects.filter(is_active=True)
        if self.instance.pk:
            from django.db.models import Q

            categories = Category.objects.filter(
                Q(is_active=True) | Q(pk=self.instance.category_id)
            )
        self.fields["category"].queryset = categories
        self.fields["category"].empty_label = "Выберите категорию"
        for name in ("kind", "price_type"):
            self.fields[name].widget.attrs["data-jelly-select"] = ""
        self.fields["price"].widget.attrs.update({"min": 0, "step": "0.01"})
        self.fields["image"].widget.attrs["accept"] = "image/jpeg,image/png,image/webp"
        self.fields["photos"].widget.attrs["accept"] = "image/jpeg,image/png,image/webp"
        from campus.models import Dormitory
        from django.db.models import Q
        self.fields["dormitory"].queryset = Dormitory.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.dormitory_id)
        )
        self.fields["dormitory"].empty_label = "Не в общежитии"

    def clean(self):
        data = super().clean()
        if data.get("kind") in (Ad.Kind.GIVE, Ad.Kind.EXCHANGE, Ad.Kind.LEND):
            data["price_type"] = Ad.PriceType.FREE
            data["price"] = 0
        photos = data.get("photos", [])
        existing = (self.instance.images.count() if self.instance.pk else 0) - len(
            data.get("delete_photos", [])
        )
        if existing + bool(data.get("image")) + len(photos) > MAX_IMAGES:
            raise forms.ValidationError(f"Можно загрузить не больше {MAX_IMAGES} фотографий.")
        return data


class PhoneInput(forms.TextInput):
    input_type = "tel"

    def __init__(self):
        super().__init__({"autocomplete": "tel", "data-phone-input": "", "placeholder": "+7 (999) 123-45-67"})

    def format_value(self, value):
        return display_phone(value) if value else value


class PhoneField(forms.CharField):
    widget = PhoneInput

    def clean(self, value):
        return normalize_phone(super().clean(value))


class SettingsForm(forms.ModelForm):
    phone = PhoneField(label="Телефон", required=False, max_length=40)

    class Meta:
        model = UserProfile
        fields = ["phone", "show_phone", "telegram", "reduce_motion"]

    def clean(self):
        data = super().clean()
        if data.get("show_phone") and not data.get("phone"):
            self.add_error("phone", "Укажите номер, чтобы разрешить звонки.")
        return data

    def save(self, commit=True):
        profile = super().save(commit=False)
        if commit:
            return save_profile(profile, changes=self.cleaned_data, user_changes={})
        return profile


class MessageForm(forms.Form):
    text = forms.CharField(
        label="Сообщение",
        max_length=4000,
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": "Здравствуйте! Объявление ещё актуально?"}
        ),
    )


class ReviewForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rating"].choices = [(value, str(value)) for value in range(1, 6)]

    class Meta:
        model = Review
        fields = ["rating", "text"]
        widgets = {
            "rating": forms.RadioSelect(),
            "text": forms.Textarea(attrs={"rows": 4}),
        }


class ProfileImageInput(forms.ClearableFileInput):
    template_name = "ads/widgets/profile_image.html"

    def __init__(self):
        super().__init__(attrs={"accept": "image/jpeg,image/png,image/webp"})


class ProfileForm(forms.ModelForm):
    first_name = forms.CharField(label="Имя", max_length=150, required=False)
    last_name = forms.CharField(label="Фамилия", max_length=150, required=False)
    phone = PhoneField(label="Телефон", required=False, max_length=40)

    class Meta:
        model = UserProfile
        fields = [
            "first_name",
            "last_name",
            "faculty",
            "group",
            "dormitory",
            "role",
            "bio",
            "phone",
            "show_phone",
            "telegram",
            "avatar",
            "cover",
        ]
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 4}),
            "avatar": ProfileImageInput(),
            "cover": ProfileImageInput(),
        }

    @property
    def details_fields(self):
        return [self[name] for name in self.fields if name not in {"avatar", "cover"}]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from campus.models import Dormitory
        from django.db.models import Q

        self.fields["dormitory"].queryset = Dormitory.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.dormitory_id)
        )
        self.fields["dormitory"].empty_label = "Не в общежитии"
        self.fields["first_name"].initial = self.instance.user.first_name
        self.fields["last_name"].initial = self.instance.user.last_name

    def save(self, commit=True):
        profile = super().save(commit=False)
        if commit:
            names = {"first_name", "last_name"}
            profile = save_profile(
                profile,
                changes={name: self.cleaned_data[name] for name in self.changed_data if name not in names},
                user_changes={name: self.cleaned_data[name] for name in self.changed_data if name in names},
            )
        return profile
