from django.db import migrations
from django.db.models import F
from django.db.models.functions import Coalesce, TruncDate


def backfill_actual_dates(apps, schema_editor):
    Project = apps.get_model('projects', 'Project')

    # Completed / archived: fill actual_end from completed_at when missing.
    Project.objects.filter(
        status__in=['completed', 'archived'],
        actual_end_date__isnull=True,
        completed_at__isnull=False,
    ).update(actual_end_date=TruncDate('completed_at'))

    # Any started project: fill actual_start from planned_start or created_at date.
    Project.objects.filter(
        status__in=['active', 'in_progress', 'on_hold', 'completed', 'archived'],
        actual_start_date__isnull=True,
    ).update(
        actual_start_date=Coalesce(F('planned_start_date'), TruncDate('created_at')),
    )


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('projects', '0015_project_hold_cancel_reason_and_stage_cancelled'),
    ]

    operations = [
        migrations.RunPython(backfill_actual_dates, noop_reverse),
    ]
