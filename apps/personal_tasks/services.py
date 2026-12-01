"""
Personal Task Recurrence Service

Mirrors the logic from apps/tasks/services.py but operates on PersonalTask.
PersonalTask recurrence is user-private — no company/project/branch required.
"""
import uuid
import datetime
import logging

from django.utils import timezone
from dateutil.relativedelta import relativedelta

logger = logging.getLogger(__name__)


def _compute_next_date(rule, from_date):
    """
    Given a RecurrenceRule and a reference date, return the next scheduled date.
    Returns None if no further occurrences are possible (end condition reached).
    """
    from apps.tasks.models import RecurrenceRule

    if rule.repeat_type == RecurrenceRule.RepeatType.DAILY:
        next_date = from_date + relativedelta(days=1)
    elif rule.repeat_type == RecurrenceRule.RepeatType.WEEKLY:
        next_date = from_date + relativedelta(weeks=1)
    elif rule.repeat_type == RecurrenceRule.RepeatType.MONTHLY:
        next_date = from_date + relativedelta(months=1)
    elif rule.repeat_type == RecurrenceRule.RepeatType.CUSTOM:
        interval = rule.custom_interval or 1
        if rule.custom_interval_unit == RecurrenceRule.CustomUnit.DAYS:
            next_date = from_date + relativedelta(days=interval)
        elif rule.custom_interval_unit == RecurrenceRule.CustomUnit.WEEKS:
            next_date = from_date + relativedelta(weeks=interval)
        elif rule.custom_interval_unit == RecurrenceRule.CustomUnit.MONTHS:
            next_date = from_date + relativedelta(months=interval)
        else:
            next_date = from_date + relativedelta(days=interval)
    else:
        return None

    # Check end-date cap
    if rule.end_type == RecurrenceRule.EndType.ON_DATE and rule.end_on_date:
        if next_date > rule.end_on_date:
            return None

    return next_date


def initialise_personal_series(personal_task):
    """
    Called once when a recurring PersonalTask is first saved.
    Sets parent_series_id and occurrence_number = 1.
    Does NOT create future occurrences — those are spawned daily.
    """
    if personal_task.parent_series_id:
        return  # Already initialised

    personal_task.parent_series_id = uuid.uuid4()
    personal_task.occurrence_number = 1
    personal_task.save(update_fields=['parent_series_id', 'occurrence_number'])


def maybe_spawn_next_personal_occurrence(parent_task):
    """
    Called by the daily Celery beat task for PersonalTask instances.

    Checks whether a new occurrence should be created for `parent_task` TODAY.
    Returns the newly created PersonalTask or None.
    """
    from apps.personal_tasks.models import PersonalTask
    from apps.tasks.models import RecurrenceRule

    if not parent_task.is_recurring or not parent_task.recurrence_rule:
        return None

    rule = parent_task.recurrence_rule

    if rule.is_paused or rule.is_ended:
        return None

    # Ensure series is initialised
    if not parent_task.parent_series_id:
        initialise_personal_series(parent_task)

    # Find the most recent occurrence in this series
    series_tasks = (
        PersonalTask.objects
        .filter(parent_series_id=parent_task.parent_series_id)
        .exclude(due_date__isnull=True)
        .order_by('-occurrence_number')
    )

    if not series_tasks.exists():
        return None

    latest = series_tasks.first()
    current_occurrence_number = latest.occurrence_number or 1

    # Check AFTER_N end condition
    if rule.end_type == RecurrenceRule.EndType.AFTER_N and rule.end_after_count:
        if current_occurrence_number >= rule.end_after_count:
            rule.is_ended = True
            rule.save(update_fields=['is_ended'])
            return None

    # Determine base date from the latest occurrence
    base_date = latest.due_date
    if base_date is None:
        return None

    next_due = _compute_next_date(rule, base_date)
    if next_due is None:
        rule.is_ended = True
        rule.save(update_fields=['is_ended'])
        return None

    today = timezone.now().date()

    if next_due != today:
        # Not due yet
        return None

    next_occurrence_number = current_occurrence_number + 1

    # Guard: do not double-create
    if PersonalTask.objects.filter(
        parent_series_id=parent_task.parent_series_id,
        occurrence_number=next_occurrence_number
    ).exists():
        return None

    # Clone the parent personal task for the new occurrence
    new_task = PersonalTask(
        user=parent_task.user,
        title=parent_task.title,
        notes=parent_task.notes,
        priority=parent_task.priority,
        due_date=next_due,
        is_completed=False,
        is_recurring=True,
        parent_series_id=parent_task.parent_series_id,
        occurrence_number=next_occurrence_number,
        order=parent_task.order,
    )
    new_task.save()

    # Clone the recurrence rule for the new occurrence
    new_rule = RecurrenceRule(
        repeat_type=rule.repeat_type,
        days_of_week=rule.days_of_week,
        days_of_month=rule.days_of_month,
        custom_interval=rule.custom_interval,
        custom_interval_unit=rule.custom_interval_unit,
        end_type=rule.end_type,
        end_after_count=rule.end_after_count,
        end_on_date=rule.end_on_date,
    )
    new_rule.save()
    new_task.recurrence_rule = new_rule
    new_task.save(update_fields=['recurrence_rule'])

    # Update rule occurrence count
    rule.occurrence_count = next_occurrence_number
    rule.save(update_fields=['occurrence_count'])

    logger.info(
        f'[PersonalRecurring] Created occurrence #{next_occurrence_number} '
        f'for series {parent_task.parent_series_id} → PersonalTask {new_task.id}'
    )

    return new_task
