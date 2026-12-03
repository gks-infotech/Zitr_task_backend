"""
Celery tasks for recurring task generation.

The `spawn_due_recurring_tasks` task is scheduled to run once per day
(at midnight UTC) by `django-celery-beat`.

It processes each active company schema independently:
  1. Project Tasks (Task model)
  2. Personal Tasks (PersonalTask model)
  3. Follow-Ups (FollowUp model)
"""
import logging
from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


def _spawn_in_active_schema(today):
    from apps.tasks.models import Task
    from apps.tasks.services import maybe_spawn_next_occurrence
    from apps.personal_tasks.models import PersonalTask
    from apps.personal_tasks.services import maybe_spawn_next_personal_occurrence
    from apps.follow_ups.models import FollowUp
    from apps.follow_ups.services import maybe_spawn_next_follow_up_occurrence

    created_count = 0
    error_count = 0

    root_tasks = Task.objects.filter(
        is_recurring=True,
        occurrence_number=1,
        recurrence_rule__isnull=False,
        recurrence_rule__is_paused=False,
        recurrence_rule__is_ended=False,
        parent_series_id__isnull=False,
    ).select_related('recurrence_rule', 'company', 'project', 'assignee', 'created_by')

    for task in root_tasks:
        try:
            new_task = maybe_spawn_next_occurrence(task)
            if new_task:
                created_count += 1
                logger.info(
                    f'[RecurringTasks] Created occurrence #{new_task.occurrence_number} '
                    f'for series {task.parent_series_id} → task {new_task.task_code}'
                )
        except Exception as exc:
            error_count += 1
            logger.error(
                f'[RecurringTasks] Error processing project task series {task.parent_series_id}: {exc}',
                exc_info=True,
            )

    personal_root_tasks = PersonalTask.objects.filter(
        is_recurring=True,
        occurrence_number=1,
        recurrence_rule__isnull=False,
        recurrence_rule__is_paused=False,
        recurrence_rule__is_ended=False,
        parent_series_id__isnull=False,
    ).select_related('recurrence_rule', 'user')

    for personal_task in personal_root_tasks:
        try:
            new_task = maybe_spawn_next_personal_occurrence(personal_task)
            if new_task:
                created_count += 1
                logger.info(
                    f'[RecurringTasks] Created personal occurrence #{new_task.occurrence_number} '
                    f'for series {personal_task.parent_series_id} → PersonalTask {new_task.id}'
                )
        except Exception as exc:
            error_count += 1
            logger.error(
                f'[RecurringTasks] Error processing personal task series {personal_task.parent_series_id}: {exc}',
                exc_info=True,
            )

    root_follow_ups = FollowUp.objects.filter(
        is_recurring=True,
        occurrence_number=1,
        recurrence_rule__isnull=False,
        recurrence_rule__is_paused=False,
        recurrence_rule__is_ended=False,
        parent_series_id__isnull=False,
    ).select_related('recurrence_rule', 'company', 'assignee', 'created_by')

    for follow_up in root_follow_ups:
        try:
            new_follow_up = maybe_spawn_next_follow_up_occurrence(follow_up)
            if new_follow_up:
                created_count += 1
                logger.info(
                    f'[RecurringTasks] Created follow-up occurrence #{new_follow_up.occurrence_number} '
                    f'for series {follow_up.parent_series_id} → FollowUp {new_follow_up.follow_up_code}'
                )
        except Exception as exc:
            error_count += 1
            logger.error(
                f'[RecurringTasks] Error processing follow-up series {follow_up.parent_series_id}: {exc}',
                exc_info=True,
            )

    return created_count, error_count


@shared_task(bind=True, name='tasks.spawn_due_recurring_tasks', max_retries=3)
def spawn_due_recurring_tasks(self):
    """
    Date-wise recurring task generator — runs daily across every active company schema.
    """
    from apps.tenants.services import for_each_active_client, tenant_context

    today = timezone.now().date()
    logger.info(f'[RecurringTasks] Running daily spawn job for {today}')

    created_count = 0
    error_count = 0
    schemas = 0

    for client in for_each_active_client():
        schemas += 1
        try:
            with tenant_context(client):
                c, e = _spawn_in_active_schema(today)
                created_count += c
                error_count += e
        except Exception as exc:
            error_count += 1
            logger.error(
                f'[RecurringTasks] Schema {client.schema_name} failed: {exc}',
                exc_info=True,
            )

    logger.info(
        f'[RecurringTasks] Done. Schemas: {schemas}, Created: {created_count}, Errors: {error_count}'
    )
    return {
        'date': str(today),
        'schemas': schemas,
        'created': created_count,
        'errors': error_count,
    }
