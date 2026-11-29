from datetime import timedelta
from zoneinfo import ZoneInfo

import django.db.models.deletion
from django.db import migrations, models


def link_existing_proposals(apps, schema_editor):
    db = schema_editor.connection.alias
    meetings = apps.get_model("campus", "Meeting").objects.using(db)
    messages = apps.get_model("ads", "Message").objects.using(db)
    yakutsk = ZoneInfo("Asia/Yakutsk")
    for meeting in meetings.select_related("place").iterator():
        place = meeting.place_note or meeting.place.name
        when = meeting.starts_at.astimezone(yakutsk).strftime("%d.%m.%Y %H:%M")
        proposal = (
            f"Предлагаю встречу: {place}, {when}. Подтвердите её в карточке встречи. "
            "Бронь появится после подтверждения."
        )
        # The service wrote both rows in the same transaction. Leave ambiguous text alone.
        candidates = list(messages.filter(
            response_id=meeting.conversation_id,
            sender_id=meeting.proposed_by_id,
            created_at__range=(meeting.created_at, meeting.created_at + timedelta(seconds=5)),
            text=proposal,
            meeting__isnull=True,
        ).values_list("pk", flat=True)[:2])
        if len(candidates) == 1:
            messages.filter(pk=candidates[0]).update(meeting_id=meeting.pk)


class Migration(migrations.Migration):

    dependencies = [
        ('ads', '0024_listing_review_and_request_reply'),
        ('campus', '0008_campusmessage_wanted_status_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='message',
            name='meeting',
            field=models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='+', to='campus.meeting',
            ),
        ),
        migrations.RunPython(link_existing_proposals, migrations.RunPython.noop),
    ]
