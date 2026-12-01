# Data migration: backfill missing planned start/end dates on projects, stages, and tasks.

from django.db import migrations
from django.db.models import Q


def backfill_planned_dates(apps, schema_editor):
    Project = apps.get_model('projects', 'Project')
    StageInstance = apps.get_model('projects', 'StageInstance')
    Task = apps.get_model('tasks', 'Task')
    from django.utils import timezone

    today = timezone.now().date()

    # 1) Projects missing start and/or end → use created_at date (or today).
    for project in Project.objects.filter(
        Q(planned_start_date__isnull=True) | Q(planned_end_date__isnull=True)
    ).iterator():
        fallback = project.created_at.date() if getattr(project, 'created_at', None) else today
        start = project.planned_start_date or fallback
        end = project.planned_end_date or start
        Project.objects.filter(pk=project.pk).update(
            planned_start_date=start,
            planned_end_date=end,
        )

    # 2) Stages inherit from their project when missing.
    for stage in StageInstance.objects.filter(
        Q(planned_start_date__isnull=True) | Q(planned_end_date__isnull=True)
    ).select_related('project').iterator():
        project = stage.project
        if not project:
            continue
        start = stage.planned_start_date or project.planned_start_date
        end = stage.planned_end_date or project.planned_end_date or start
        if start or end:
            StageInstance.objects.filter(pk=stage.pk).update(
                planned_start_date=start,
                planned_end_date=end,
            )

    # 3) Tasks inherit planned_start / due_date from project when missing.
    for task in Task.objects.filter(
        Q(planned_start_date__isnull=True) | Q(due_date__isnull=True)
    ).select_related('project').iterator():
        project = task.project
        if not project:
            continue
        start = task.planned_start_date or project.planned_start_date
        due = task.due_date or project.planned_end_date or start
        if start or due:
            Task.objects.filter(pk=task.pk).update(
                planned_start_date=start,
                due_date=due,
            )


def noop_reverse(apps, schema_editor):
    # Irreversible data backfill — leave dates in place on reverse.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('projects', '0012_stageinstance_deleted_predefined_tasks'),
        ('tasks', '0014_task_is_additional_alter_task_task_type'),
    ]

    operations = [
        migrations.RunPython(backfill_planned_dates, noop_reverse),
    ]
