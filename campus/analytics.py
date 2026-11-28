from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce, Least

from ads.models import Message
from .models import CampusMessage, Meeting


def confirmed_meetings():
    return Meeting.objects.filter(status__in=(
        Meeting.Status.ON_LOAN, Meeting.Status.RETURN_PENDING, Meeting.Status.COMPLETED,
    ))


def campus_metrics(since=None, until=None):
    requests = CampusMessage.objects.filter(kind=CampusMessage.Kind.WANTED)
    meetings = confirmed_meetings()
    if since is not None:
        requests = requests.filter(created_at__gte=since)
        meetings = meetings.filter(created_at__gte=since)
    if until is not None:
        requests = requests.filter(created_at__lt=until)
        meetings = meetings.filter(created_at__lt=until)

    public_replies = CampusMessage.objects.filter(
        reply_to_id=OuterRef("pk"), created_at__gte=OuterRef("created_at"),
    ).exclude(author_id=OuterRef("author_id"))
    private_replies = Message.objects.filter(
        wanted_request_id=OuterRef("pk"), created_at__gte=OuterRef("created_at"),
    ).exclude(sender_id=OuterRef("author_id"))
    requests = requests.alias(
        public_reply=Subquery(public_replies.order_by("created_at").values("created_at")[:1]),
        private_reply=Subquery(private_replies.order_by("created_at").values("created_at")[:1]),
    ).annotate(first_reply=Coalesce(Least("public_reply", "private_reply"), "public_reply", "private_reply"))

    response_times = ExpressionWrapper(F("first_reply") - F("created_at"), output_field=DurationField())
    request_metrics = requests.aggregate(
        request_count=Count("pk"),
        answered_count=Count("pk", filter=Q(first_reply__isnull=False)),
        average_response_time=Avg(response_times),
    )
    return {**request_metrics, "confirmed_transfers": meetings.count()}
