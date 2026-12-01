"""
Celery tasks for recurring task generation.

The `spawn_due_recurring_tasks` task is scheduled to run once per day
(at midnight UTC) by `django-celery-beat`.

It processes:
  1. Project Tasks (Task model) — finds active series roots and spawns next occurrence.
  2. Personal Tasks (PersonalTask model) — same logic for user-private recurring tasks.
"""
import logging
from celery import shared_task
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(bind=True, name='tasks.spawn_due_recurring_tasks', max_retries=3)
def spawn_due_recurring_tasks(self):
    """
    Date-wise recurring task generator — runs daily.

    For every active recurring series (project Tasks, PersonalTasks, and FollowUps),
    compute whether today is the next scheduled date. If yes, create exactly one new occurrence.
    """
    from apps.tasks.models import Task
    from apps.tasks.services import maybe_spawn_next_occurrence
    from apps.personal_tasks.models import PersonalTask
    from apps.personal_tasks.services import maybe_spawn_next_personal_occurrence
    from apps.follow_ups.models import FollowUp
    from apps.follow_ups.services import maybe_spawn_next_follow_up_occurrence

    today = timezone.now().date()
    logger.info(f'[RecurringTasks] Running daily spawn job for {today}')

    created_count = 0
    error_count = 0

    # ── 1. Project Tasks ─────────────────────────────────────────────────────
    root_tasks = Task.objects.filter(
        is_recurring=True,
        occurrence_number=1,
        recurrence_rule__isnull=False,
        recurrence_rule__is_paused=False,
        recurrence_rule__is_ended=False,
        parent_series_id__isnull=False,
    ).select_related('recurrence_rule', 'company', 'project', 'assignee', 'created_by')

    logger.info(f'[RecurringTasks] Found {root_tasks.count()} active project task series roots')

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

    # ── 2. Personal Tasks ─────────────────────────────────────────────────────
    personal_root_tasks = PersonalTask.objects.filter(
        is_recurring=True,
        occurrence_number=1,
        recurrence_rule__isnull=False,
        recurrence_rule__is_paused=False,
        recurrence_rule__is_ended=False,
        parent_series_id__isnull=False,
    ).select_related('recurrence_rule', 'user')

    logger.info(f'[RecurringTasks] Found {personal_root_tasks.count()} active personal task series roots')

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

    # ── 3. Follow-Ups ─────────────────────────────────────────────────────────
    root_follow_ups = FollowUp.objects.filter(
        is_recurring=True,
        occurrence_number=1,
        recurrence_rule__isnull=False,
        recurrence_rule__is_paused=False,
        recurrence_rule__is_ended=False,
        parent_series_id__isnull=False,
    ).select_related('recurrence_rule', 'company', 'assignee', 'created_by')

    logger.info(f'[RecurringTasks] Found {root_follow_ups.count()} active follow-up series roots')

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

    logger.info(
        f'[RecurringTasks] Done. Created: {created_count}, Errors: {error_count}'
    )
    return {
        'date': str(today),
        'created': created_count,
        'errors': error_count,
    }


