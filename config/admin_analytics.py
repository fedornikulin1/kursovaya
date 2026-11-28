from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Count, DateField, Q
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone

from ads.models import Ad
from campus.analytics import confirmed_meetings
from campus.models import CampusMessage
from support.models import ContentReport, SupportTicket


def activity_report(*, since, until, today, monthly, permitted):
    series = {}
    breakdowns = []
    requests = CampusMessage.objects.filter(kind=CampusMessage.Kind.WANTED)
    def bounded(queryset, field):
        queryset = queryset.filter(**{f"{field}__lt": until})
        if since is not None:
            return queryset.filter(**{f"{field}__gte": since})
        return queryset

    def add_series(key, label, queryset, field="created_at"):
        bucket = TruncMonth(field, output_field=DateField()) if monthly else TruncDate(field)
        rows = bounded(queryset, field).annotate(bucket=bucket).values("bucket").annotate(count=Count("pk"))
        series[key] = {"label": label, "counts": {row["bucket"]: row["count"] for row in rows.order_by("bucket")}}

    if permitted["listings"]:
        published = Ad.objects.filter(published_at__isnull=False)
        add_series("listings", "Публикации", published, "published_at")
        categories = bounded(published, "published_at").values("category__name").annotate(count=Count("pk"))
        breakdowns.append({
            "title": "Объявления по категориям",
            "rows": [(row["category__name"], row["count"]) for row in categories.order_by("-count", "category__name")],
        })
    if permitted["users"]:
        add_series("users", "Новые аккаунты", get_user_model().objects.all(), "date_joined")
    add_series("chat", "Сообщения в чате", CampusMessage.objects.all())
    add_series("requests", "Запросы «Ищу вещь»", requests)
    add_series("transfers", "Подтверждённые передачи", confirmed_meetings())

    rooms = bounded(requests, "created_at").values("dormitory__name").annotate(count=Count("pk"))
    breakdowns.append({
        "title": "Запросы по комнатам чата",
        "rows": [(row["dormitory__name"] or "Общий чат", row["count"]) for row in rooms.order_by("-count", "dormitory__name")],
    })

    if permitted["reports"]:
        reports = ContentReport.objects.all()
        add_series("reports", "Жалобы", reports)
        states = bounded(reports, "created_at").aggregate(
            open=Count("pk", filter=Q(status__in=(ContentReport.Status.NEW, ContentReport.Status.REVIEW))),
            resolved=Count("pk", filter=Q(status=ContentReport.Status.RESOLVED)),
            dismissed=Count("pk", filter=Q(status=ContentReport.Status.DISMISSED)),
        )
        breakdowns.append({"title": "Жалобы по статусу", "rows": [
            ("Ожидают решения", states["open"]),
            ("Меры приняты", states["resolved"]),
            ("Нарушение не подтвердилось", states["dismissed"]),
        ]})
    if permitted["support"]:
        tickets = SupportTicket.objects.filter(content_report__isnull=True)
        add_series("support", "Обращения", tickets)
        states = bounded(tickets, "created_at").aggregate(
            open=Count("pk", filter=Q(status=SupportTicket.Status.OPEN)),
            answered=Count("pk", filter=Q(status=SupportTicket.Status.ANSWERED)),
            closed=Count("pk", filter=Q(status=SupportTicket.Status.CLOSED)),
        )
        breakdowns.append({"title": "Обращения в поддержку по статусу", "rows": [
            ("Ждут ответа", states["open"]),
            ("Поддержка ответила", states["answered"]),
            ("Закрыты", states["closed"]),
        ]})

    dates = []
    if monthly:
        first = min((day for item in series.values() for day in item["counts"]), default=today.replace(day=1))
        while first <= today:
            dates.append(first)
            first = (first + timedelta(days=32)).replace(day=1)
    else:
        first = timezone.localtime(since).date()
        dates = [first + timedelta(days=offset) for offset in range((today - first).days + 1)]

    for item in series.values():
        item["total"] = sum(item["counts"].values())
    return series, breakdowns, dates
