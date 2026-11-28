import csv
from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib.admin import AdminSite
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.timesince import timesince
from django.views.decorators.http import require_safe


class WorkspaceAdminMixin:
    """Keep list headings concise while retaining native filters and permissions."""

    change_list_template = "admin/workspace_change_list.html"
    quick_filter_field = None
    quick_filter_choices = ()

    def get_action_choices(self, request, default_choices=None):
        if default_choices is None:
            default_choices = [("", "Выберите действие")]
        return super().get_action_choices(request, default_choices)

    def changelist_view(self, request, extra_context=None):
        context = {"title": self.model._meta.verbose_name_plural.capitalize()}
        if self.quick_filter_field:
            query = request.GET.copy()
            current = query.pop(self.quick_filter_field, [""])[-1]
            query.pop("p", None)
            shortcuts = []
            for value, label in self.quick_filter_choices:
                params = query.copy()
                if value:
                    params[self.quick_filter_field] = value
                shortcuts.append({"label": label, "url": f"?{params.urlencode()}", "current": value == current})
            context["quick_filters"] = shortcuts
        context.update(extra_context or {})
        return super().changelist_view(request, extra_context=context)


class CampusAdminSite(AdminSite):
    site_header = "ДоскаСВФУ · управление"
    site_title = "Управление ДоскойСВФУ"
    index_title = "Обзор площадки"
    index_template = "admin/campus_index.html"

    def get_urls(self):
        return [
            path("statistics/", self.admin_view(self.statistics), name="campus_statistics"),
            path("search/", self.admin_view(self.search), name="campus_search"),
        ] + super().get_urls()

    def each_context(self, request):
        return {**super().each_context(request), "can_view_statistics": self.can_view_statistics(request)}

    def can_view_statistics(self, request):
        return request.user.has_perms(["campus.view_campusmessage", "campus.view_meeting"])

    @method_decorator(require_safe)
    def statistics(self, request):
        if not self.can_view_statistics(request):
            raise PermissionDenied
        from campus.analytics import campus_metrics
        from ads.models import Ad
        from support.models import ContentReport, SupportTicket
        from .admin_analytics import activity_report

        periods = {"7": "За 7 дней", "30": "За 30 дней", "all": "За всё время"}
        period = request.GET.get("period", "30")
        if period not in periods:
            period = "30"
        now = timezone.now()
        today = timezone.localdate(now)
        monthly = period == "all"
        since = None if monthly else datetime.combine(
            today - timedelta(days=int(period) - 1), time.min, tzinfo=timezone.get_current_timezone(),
        )
        until = datetime.combine(today + timedelta(days=1), time.min, tzinfo=timezone.get_current_timezone())
        metrics = campus_metrics(since, until)
        permitted = {
            key: self.get_model_admin(model).has_view_or_change_permission(request)
            for key, model in (
                ("listings", Ad), ("users", get_user_model()),
                ("reports", ContentReport), ("support", SupportTicket),
            )
        }
        series, breakdowns, dates = activity_report(
            since=since, until=until, today=today, monthly=monthly, permitted=permitted,
        )
        if request.GET.get("format") == "csv":
            response = HttpResponse(content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = f'attachment; filename="doska-statistics-{period}.csv"'
            response.write("\ufeff")
            writer = csv.writer(response, delimiter=";")
            writer.writerow(["Период", *(item["label"] for item in series.values())])
            writer.writerows([day.isoformat(), *(item["counts"].get(day, 0) for item in series.values())] for day in dates)
            return response

        selected = request.GET.get("metric", "")
        if selected not in series:
            selected = next(iter(series))
        active = series[selected]
        scale = max(1, max(active["counts"].values(), default=0))
        step = max(1, (len(dates) + 6) // 7)
        chart = [
            {
                "date": day, "count": count, "percent": round(100 * count / scale),
                "tick": index % step == 0,
            }
            for index, day in enumerate(dates)
            for count in (active["counts"].get(day, 0),)
        ]
        average = metrics["average_response_time"]
        average_label = "—"
        if average is not None:
            average_label = "Меньше минуты" if average < timedelta(minutes=1) else timesince(now - average, now)
        return render(request, "admin/campus_statistics.html", {
            **self.each_context(request),
            **metrics,
            "title": "Статистика площадки",
            "period": period,
            "periods": periods,
            "average_label": average_label,
            "response_rate": round(100 * metrics["answered_count"] / metrics["request_count"]) if metrics["request_count"] else None,
            "selected": selected,
            "series": series,
            "active": active,
            "breakdowns": breakdowns,
            "chart": chart,
            "scale": scale,
            "monthly": monthly,
            "first_day": dates[0],
            "today": today,
        })

    @method_decorator(require_safe)
    def search(self, request):
        from ads.models import Ad
        from support.models import ContentReport, SupportTicket

        query = request.GET.get("q", "").strip()[:150]
        user_model = get_user_model()
        groups = []
        for model, title, ordering in [
            (Ad, "Объявления", "-created_at"),
            (user_model, "Пользователи", "username"),
            (ContentReport, "Жалобы", "-created_at"),
            (SupportTicket, "Обращения в поддержку", "-updated_at"),
        ]:
            model_admin = self.get_model_admin(model)
            if not model_admin.has_view_or_change_permission(request):
                continue
            group = {"title": title, "items": []}
            groups.append(group)
            if not query:
                continue
            queryset, duplicates = model_admin.get_search_results(request, model_admin.get_queryset(request), query)
            if duplicates:
                queryset = queryset.distinct()
            opts = model._meta
            route = f"admin:{opts.app_label}_{opts.model_name}"
            for obj in queryset.order_by(ordering, "pk")[:6]:
                if not model_admin.has_view_or_change_permission(request, obj):
                    continue
                group["items"].append({
                    "label": obj.target_label if model is ContentReport else str(obj),
                    "status": obj.get_status_display() if model is not user_model else (
                        "Активен" if obj.is_active else "Заблокирован"
                    ),
                    "url": reverse(f"{route}_change", args=[obj.pk]),
                })
            group["list_url"] = f"{reverse(f'{route}_changelist')}?{urlencode({'q': query})}"

        return render(request, "admin/campus_search.html", {
            **self.each_context(request),
            "title": "Поиск по площадке",
            "query": query,
            "search_groups": groups,
            "has_results": any(group["items"] for group in groups),
        })

    def index(self, request, extra_context=None):
        from ads.models import Ad
        from support.models import ContentReport, SupportTicket

        context = {"dashboard_cards": []}
        cards = context["dashboard_cards"]
        if self.get_model_admin(ContentReport).has_view_or_change_permission(request):
            report_base = reverse("admin:support_contentreport_changelist")
            new_reports = f"{report_base}?status__exact={ContentReport.Status.NEW}"
            reviewing_reports = f"{report_base}?status__exact={ContentReport.Status.REVIEW}"
            pending = ContentReport.objects.filter(status__in=[ContentReport.Status.NEW, ContentReport.Status.REVIEW])
            counts = dict(pending.order_by().values_list("status").annotate(total=Count("pk")))
            context.update(
                report_queue=pending.order_by("created_at", "pk")[:5],
                reports_url=report_base,
            )
            cards.extend([
                {"label": "Новые жалобы", "count": counts.get(ContentReport.Status.NEW, 0), "url": new_reports, "tone": "amber", "icon": "bell"},
                {"label": "Жалобы на рассмотрении", "count": counts.get(ContentReport.Status.REVIEW, 0), "url": reviewing_reports, "tone": "violet", "icon": "document"},
            ])

        if self.get_model_admin(SupportTicket).has_view_or_change_permission(request):
            support_base = reverse("admin:support_supportticket_changelist")
            awaiting = f"{support_base}?status__exact={SupportTicket.Status.OPEN}"
            pending = SupportTicket.objects.filter(status=SupportTicket.Status.OPEN)
            context.update(
                support_queue=pending.select_related("user").order_by("updated_at", "pk")[:5],
                support_url=support_base,
            )
            cards.append({"label": "Ждут ответа поддержки", "count": pending.count(), "url": awaiting, "tone": "blue", "icon": "chat"})

        if self.get_model_admin(Ad).has_view_or_change_permission(request):
            url = reverse("admin:ads_ad_changelist")
            cards.append({
                "label": "Активные объявления",
                "count": Ad.objects.filter(status=Ad.Status.ACTIVE, moderation_hidden=False).count(),
                "url": f"{url}?status__exact={Ad.Status.ACTIVE}&moderation_hidden__exact=0",
                "tone": "green",
                "icon": "grid",
            })
        context.update(extra_context or {})
        return super().index(request, context)

    def get_app_list(self, request, app_label=None):
        apps = super().get_app_list(request, app_label)
        names = {
            "Ad": "Объявления",
            "AdImage": "Фотографии",
            "Category": "Категории",
            "Favorite": "Избранное",
            "Response": "Отклики и разговоры",
            "Review": "Отзывы",
            "UserProfile": "Профили",
        }
        # Private bodies are accessible only through the audited superuser view.
        for app in apps:
            if app["app_label"] == "ads":
                app["name"] = "Маркетплейс"
                app["models"] = [
                    model
                    for model in app["models"]
                    if model["object_name"] not in {"Favorite", "Response"}
                ]
                for model in app["models"]:
                    model["name"] = names.get(model["object_name"], model["name"])
            elif app["app_label"] == "auth":
                app["name"] = "Участники и доступ"
            elif app["app_label"] == "axes":
                app["name"] = "Защита входа"
            elif app["app_label"] == "token_blacklist":
                app["name"] = "Сессии приложения"
        priority = {"support": 0, "ads": 1, "auth": 2}
        apps.sort(key=lambda app: priority.get(app["app_label"], 3))
        return apps
