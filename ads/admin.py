from urllib.parse import urlencode

from django import forms
from django.contrib import admin, messages
from django.forms.models import BaseInlineFormSet
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from config.admin_site import WorkspaceAdminMixin
from .authentication import APPROVED_STUDENTS, block_account, revoke_refresh_tokens, set_account_access
from .models import Ad, AdImage, Category, Favorite, FoodShop, Message, Response, Review, UserProfile
from .validators import MAX_IMAGES


@admin.register(Category)
class CategoryAdmin(WorkspaceAdminMixin, admin.ModelAdmin):
    list_display = ["name", "sort_order", "is_active"]
    list_editable = ["sort_order", "is_active"]


@admin.register(FoodShop)
class FoodShopAdmin(WorkspaceAdminMixin, admin.ModelAdmin):
    list_display = ["title", "owner", "dormitory", "is_open", "moderation_hidden"]
    list_filter = ["is_open", "moderation_hidden", "dormitory"]
    list_select_related = ["owner", "dormitory"]
    search_fields = ["title__search_lower__contains", "owner__username__search_lower__contains"]
    autocomplete_fields = ["owner"]


class AdImageFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        total = sum(
            bool(form.cleaned_data.get("image"))
            for form in self.forms
            if not form.cleaned_data.get("DELETE", False)
        )
        if total + bool(self.instance.image) > MAX_IMAGES:
            raise forms.ValidationError("Всего можно сохранить до 8 фотографий, включая обложку.")


class AdImageInline(admin.TabularInline):
    model = AdImage
    formset = AdImageFormSet
    verbose_name = "Фотография"
    verbose_name_plural = "Дополнительные фотографии"
    extra = 0
    max_num = MAX_IMAGES

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "position":
            kwargs["label"] = "Порядок"
        return super().formfield_for_dbfield(db_field, request, **kwargs)


@admin.register(Ad)
class AdAdmin(WorkspaceAdminMixin, admin.ModelAdmin):
    list_display_links = ["title"]
    list_display = ["thumbnail", "title", "category", "author_link", "listing_price", "listing_status", "created_at"]
    list_filter = ["category", "status", "kind", "moderation_hidden"]
    search_fields = [f"{field}__search_lower__contains" for field in ("title", "description", "author__username")]
    search_help_text = "Название, описание или автор"
    quick_filter_field = "status__exact"
    quick_filter_choices = [("", "Все статусы"), *Ad.Status.choices]
    show_facets = admin.ShowFacets.NEVER
    inlines = [AdImageInline]
    list_select_related = ["category", "author"]
    autocomplete_fields = ["author"]
    readonly_fields = ["created_at", "updated_at"]
    actions = ["archive_listings", "publish_listings"]

    @admin.display(description="Фото")
    def thumbnail(self, obj):
        if obj.cover:
            return format_html('<img class="admin-listing-thumb" src="{}" alt="">', obj.cover.url)
        return "—"

    def get_list_display(self, request):
        columns = super().get_list_display(request)
        users = self.admin_site.get_model_admin(get_user_model())
        return columns if users.has_view_or_change_permission(request) else [
            "author" if column == "author_link" else column for column in columns
        ]

    @admin.display(description="Автор", ordering="author__username")
    def author_link(self, obj):
        return format_html('<a href="{}">{}</a>', reverse("admin:auth_user_change", args=[obj.author_id]), obj.author)

    @admin.display(description="Цена", ordering="price")
    def listing_price(self, obj):
        return obj.price_label

    @admin.display(description="Статус", ordering="status")
    def listing_status(self, obj):
        if obj.moderation_hidden:
            tone, label = "admin-tag-negative", "Скрыто модератором"
        elif obj.status == Ad.Status.ACTIVE and not obj.author.is_active:
            tone, label = "admin-tag-negative", "Вход автора закрыт"
        else:
            tone = "admin-tag-positive" if obj.status == Ad.Status.ACTIVE else ""
            label = obj.get_status_display()
        return format_html('<span class="admin-tag {}">{}</span>', tone, label)

    def get_queryset(self, request):
        queryset = super().get_queryset(request).prefetch_related("images")
        if request.method == "POST" and request.resolver_match.url_name == "ads_ad_change":
            return queryset.select_for_update()
        return queryset

    @admin.action(description="Убрать в архив", permissions=["change"])
    def archive_listings(self, request, queryset):
        for ad in queryset:
            ad.status = Ad.Status.ARCHIVED
            ad.save(update_fields=["status", "updated_at"])
            self.log_change(request, ad, "Объявление убрано в архив")
        self.message_user(request, "Объявления убраны в архив.", messages.SUCCESS)

    @admin.action(description="Опубликовать", permissions=["change"])
    @transaction.atomic
    def publish_listings(self, request, queryset):
        for ad in queryset.select_for_update():
            ad.status = Ad.Status.ACTIVE
            try:
                ad.full_clean()
            except ValidationError:
                self.message_user(
                    request,
                    f"Не удалось опубликовать «{ad.title}»: проверьте поля объявления.",
                    messages.ERROR,
                )
                continue
            ad.save(update_fields=["status", "updated_at"])
            self.log_change(request, ad, "Объявление опубликовано")
        self.message_user(request, "Публикация проверенных объявлений завершена.")


@admin.register(Response)
class ResponseAdmin(admin.ModelAdmin):
    list_display = ["ad", "user", "is_accepted", "updated_at"]
    list_filter = ["is_accepted"]
    fields = ["ad", "user", "is_accepted", "created_at", "updated_at"]
    readonly_fields = fields

    def get_queryset(self, request):
        return super().get_queryset(request).filter(ad__isnull=False)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Review)
class ReviewAdmin(WorkspaceAdminMixin, admin.ModelAdmin):
    list_display = ["from_user", "to_user", "rating", "created_at"]
    list_filter = ["rating"]


class ProfileInline(admin.StackedInline):
    model = UserProfile
    can_delete = False
    extra = 0
    readonly_fields = ["avatar", "cover"]


User = get_user_model()
admin.site.unregister(User)


class AccountAccessForm(forms.Form):
    reason = forms.CharField(label="Причина для журнала", max_length=200, widget=forms.Textarea(attrs={"rows": 3}))


@admin.register(User)
class CampusUserAdmin(WorkspaceAdminMixin, UserAdmin):
    inlines = [ProfileInline]
    list_display = ["username", "name", "email", "access_status", "access_link"]
    list_filter = ["is_active", "is_staff", "groups", "date_joined"]
    search_fields = [f"{field}__search_lower__contains" for field in ("username", "first_name", "last_name", "email")]
    search_help_text = "Логин, имя, фамилия или почта"
    quick_filter_field = "is_active__exact"
    quick_filter_choices = (("", "Все аккаунты"), ("1", "Активные"), ("0", "Вход закрыт"))
    show_facets = admin.ShowFacets.NEVER
    change_form_template = "admin/student_change_form.html"
    actions = ["approve_students", "block_accounts", "unblock_accounts"]

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and (obj is None or not obj.is_superuser)

    def get_list_display(self, request):
        columns = super().get_list_display(request)
        return columns if request.user.is_superuser else [column for column in columns if column != "access_link"]

    @admin.display(description="Имя")
    def name(self, account):
        return account.get_full_name() or "Не указано"

    @admin.display(description="Доступ", ordering="is_active")
    def access_status(self, account):
        if account.is_superuser:
            return format_html('<span class="admin-tag">{}</span>', "Суперадминистратор")
        return format_html(
            '<span class="admin-tag {}">{}</span>',
            "admin-tag-positive" if account.is_active else "admin-tag-negative",
            "Активен" if account.is_active else "Вход закрыт",
        )

    @admin.display(description="Действие")
    def access_link(self, account):
        if account.is_superuser:
            return ""
        action = "block" if account.is_active else "restore"
        return format_html(
            '<a class="{}" href="{}">{}</a>',
            "admin-danger-text" if account.is_active else "admin-restore-text",
            reverse("admin:student_access", args=[account.pk, action]),
            "Заблокировать" if account.is_active else "Разблокировать",
        )

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None:
            return fieldsets
        return [
            (label, {**options, "fields": [field for field in options["fields"] if field not in {"password", "is_active"}]})
            for label, options in fieldsets
        ]

    def get_actions(self, request):
        actions = super().get_actions(request)
        # Use Django's individual deletion confirmation on the user's page.
        actions.pop("delete_selected", None)
        return actions

    def get_readonly_fields(self, request, obj=None):
        # Blocking must use the action so outstanding credentials are revoked.
        return ("is_active",) if obj is not None else ()

    def get_deleted_objects(self, objs, request):
        deleted, counts, permissions, protected = super().get_deleted_objects(objs, request)
        if request.user.is_superuser:
            # Read-only models such as conversations disallow standalone deletion.
            # Account deletion still uses the actual database cascade and protection rules.
            permissions = set()
        return deleted, counts, permissions, protected

    @transaction.atomic
    def delete_model(self, request, obj):
        revoke_refresh_tokens(obj)
        super().delete_model(request, obj)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        query = urlencode({"author__id__exact": object_id})
        context = {
            "listing_history_url": f"{reverse('admin:ads_ad_changelist')}?{query}"
            if request.user.has_perm("ads.view_ad") or request.user.has_perm("ads.change_ad") else "",
            "campus_history_url": f"{reverse('admin:campus_campusmessage_changelist')}?{query}"
            if request.user.has_perm("campus.view_campusmessage") or request.user.has_perm("campus.change_campusmessage") else "",
            "private_history_url": reverse("admin:student_dialogues", args=[int(object_id)])
            if request.user.is_superuser and object_id.isascii() and object_id.isdecimal()
            and len(object_id) <= 19 else "",
        }
        return super().change_view(request, object_id, form_url, {**context, **(extra_context or {})})

    def get_urls(self):
        return [
            path(
                "<int:object_id>/access/<str:action>/",
                self.admin_site.admin_view(require_http_methods(["GET", "HEAD", "POST"])(self.account_access)),
                name="student_access",
            ),
            path(
                "<int:object_id>/dialogues/",
                self.admin_site.admin_view(never_cache(self.private_dialogues)),
                name="student_dialogues",
            )
        ] + super().get_urls()

    def account_access(self, request, object_id, action):
        if not request.user.is_superuser:
            raise PermissionDenied
        if action not in ("block", "restore"):
            raise Http404
        account = get_object_or_404(User, pk=object_id)
        if account.is_superuser or account.pk == request.user.pk:
            raise PermissionDenied
        active = action == "restore"
        label = "Разблокировать аккаунт" if active else "Заблокировать аккаунт"
        back_url = reverse("admin:auth_user_change", args=[account.pk])
        form = AccountAccessForm(request.POST if request.method == "POST" else None)
        if form.is_valid():
            with transaction.atomic():
                try:
                    account, changed = set_account_access(object_id, actor=request.user, active=active)
                except ValidationError as error:
                    form.add_error(None, error)
                else:
                    if changed:
                        event = "Блокировка снята" if active else "Вход заблокирован, токены обновления отозваны"
                        self.log_change(request, account, f"{event}. Причина: {form.cleaned_data['reason']}")
                        self.message_user(request, event, messages.SUCCESS)
                    return redirect(back_url)
        return render(request, "admin/student_access.html", {
            **self.admin_site.each_context(request),
            "title": label,
            "account": account,
            "restoring": active,
            "form": form,
            "back_url": back_url,
        })

    def private_dialogues(self, request, object_id):
        if not request.user.is_superuser:
            raise PermissionDenied
        account = get_object_or_404(User, pk=object_id)
        threads = Response.objects.filter(
            Q(user=account) | Q(direct_peer=account) | Q(ad__author=account)
        ).select_related("ad", "user", "direct_peer").order_by("-updated_at", "-pk")

        class AuditForm(forms.Form):
            thread = forms.ModelChoiceField(queryset=threads, label="Диалог")
            reason = forms.CharField(min_length=8, max_length=200, label="Причина просмотра")
            page = forms.IntegerField(min_value=1, required=False, widget=forms.HiddenInput)

        form = AuditForm(request.POST if request.method == "POST" else None)
        page = None
        if request.method == "POST" and form.is_valid():
            thread = form.cleaned_data["thread"]
            reason = form.cleaned_data["reason"]
            self.log_change(request, account, f"Просмотр личного диалога № {thread.pk}. Причина: {reason}")
            page = Paginator(
                thread.messages.select_related("sender").order_by("pk"), 50
            ).get_page(form.cleaned_data["page"] or 1)
        return render(request, "admin/student_dialogues.html", {
            **self.admin_site.each_context(request),
            "title": f"Личные диалоги · {account.get_username()}",
            "account": account,
            "form": form,
            "page": page,
        })

    @admin.action(description="Подтвердить статус студента", permissions=["change"])
    def approve_students(self, request, queryset):
        from django.contrib.auth.models import Group

        group, _ = Group.objects.get_or_create(name=APPROVED_STUDENTS)
        for account in queryset.filter(is_staff=False, is_superuser=False):
            account.groups.add(group)
            self.log_change(request, account, "Подтверждён статус студента")
        self.message_user(request, "Выбранные студенческие аккаунты подтверждены.")

    @admin.action(description="Заблокировать аккаунты", permissions=["change"])
    @transaction.atomic
    def block_accounts(self, request, queryset):
        for account_id in queryset.filter(is_superuser=False).exclude(pk=request.user.pk).values_list("pk", flat=True):
            try:
                account, changed = block_account(account_id, actor=request.user)
            except ValidationError:
                continue
            if changed:
                self.log_change(request, account, "Вход заблокирован, токены обновления отозваны")
        self.message_user(request, "Выбранные аккаунты заблокированы.")

    @admin.action(description="Снять блокировку аккаунтов", permissions=["change"])
    @transaction.atomic
    def unblock_accounts(self, request, queryset):
        for account_id in queryset.filter(is_superuser=False, is_active=False).values_list("pk", flat=True):
            try:
                account, changed = set_account_access(account_id, actor=request.user, active=True)
            except ValidationError:
                continue
            if changed:
                self.log_change(request, account, "Блокировка снята")
        self.message_user(request, "Блокировка выбранных аккаунтов снята.")


admin.site.register(Favorite)
# Seller/buyer message bodies are not part of the administrative workspace.
admin.site.site_header = "ДоскаСВФУ — управление"
admin.site.site_title = "ДоскаСВФУ"
