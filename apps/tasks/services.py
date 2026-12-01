"""
Recurring Task Service – Phone-alarm model.

Design principle:
  Only ONE new occurrence is created per series per day.
  The Celery beat job (`tasks.spawn_due_recurring_tasks`) calls
  `maybe_spawn_next_occurrence` for every active series once per day.

  At task-creation time we NO LONGER pre-create future occurrences.
  We only initialise the series (parent_series_id, occurrence_number=1).
"""
import uuid
import datetime
from django.utils import timezone
from dateutil.relativedelta import relativedelta


def _compute_next_date(rule, from_date):
    """
    Given a RecurrenceRule and a reference date, return the next scheduled date.
    Returns None if no further occurrences are possible (end condition reached).
    """
    from apps.tasks.models import RecurrenceRule

    # Compute candidate next date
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
        return None  # Unknown type

    # Check end-date cap
    if rule.end_type == RecurrenceRule.EndType.ON_DATE and rule.end_on_date:
        if next_date > rule.end_on_date:
            return None

    return next_date


def initialise_series(parent_task):
    """
    Called once when a recurring task is first saved.
    Sets parent_series_id and occurrence_number = 1 on the parent task.
    Does NOT create any future occurrences.
    """
    if parent_task.parent_series_id:
        return  # Already initialised

    parent_task.parent_series_id = uuid.uuid4()
    parent_task.occurrence_number = 1
    parent_task._skip_audit_signal = True
    parent_task.save(update_fields=['parent_series_id', 'occurrence_number'])


def maybe_spawn_next_occurrence(parent_task):
    """
    Called by the daily Celery beat task.

    Checks whether a new occurrence should be created for `parent_task` TODAY.
    A new occurrence is created if and only if:
      1. The task is_recurring and has a valid recurrence_rule.
      2. The rule is not paused or ended.
      3. Today's date equals the next computed scheduled date.
      4. No task in the same series with the same occurrence_number already exists.
    
    Returns the newly created Task or None.
    """
    from apps.tasks.models import Task, RecurrenceRule

    if not parent_task.is_recurring or not parent_task.recurrence_rule:
        return None

    rule = parent_task.recurrence_rule

    if rule.is_paused or rule.is_ended:
        return None

    # Ensure parent is initialised
    if not parent_task.parent_series_id:
        initialise_series(parent_task)

    # Find the most recent occurrence in this series
    series_tasks = (
        Task.objects.filter(parent_series_id=parent_task.parent_series_id)
        .exclude(planned_start_date__isnull=True)
        .order_by('-occurrence_number')
    )

    if not series_tasks.exists():
        return None

    latest = series_tasks.first()
    current_occurrence_number = latest.occurrence_number or 1

    # Check AFTER_N end condition
    if rule.end_type == RecurrenceRule.EndType.AFTER_N and rule.end_after_count:
        if current_occurrence_number >= rule.end_after_count:
            # Series is exhausted — mark rule as ended
            rule.is_ended = True
            rule.save(update_fields=['is_ended'])
            return None

    # Determine the base date from the latest occurrence
    base_date = latest.planned_start_date
    if base_date is None:
        base_date = latest.due_date
    if base_date is None:
        return None

    next_start = _compute_next_date(rule, base_date)
    if next_start is None:
        # End condition reached
        rule.is_ended = True
        rule.save(update_fields=['is_ended'])
        return None

    today = timezone.now().date()

    if next_start != today:
        # Not due yet, or was missed (we only generate on-the-day)
        return None

    next_occurrence_number = current_occurrence_number + 1

    # Guard: do not double-create
    if Task.objects.filter(
        parent_series_id=parent_task.parent_series_id,
        occurrence_number=next_occurrence_number
    ).exists():
        return None

    # Compute due_date using same duration as parent
    parent_start = parent_task.planned_start_date or parent_task.due_date
    parent_due = parent_task.due_date or parent_task.planned_start_date
    if parent_start and parent_due:
        duration = parent_due - parent_start
    else:
        duration = datetime.timedelta(days=0)

    # Clone the parent task for the new occurrence
    new_task = Task(
        company=parent_task.company,
        project=parent_task.project,
        branch=parent_task.branch,
        stage_instance=parent_task.stage_instance,
        title=parent_task.title,
        description=parent_task.description,
        priority=parent_task.priority,
        task_type=parent_task.task_type,
        assignee=parent_task.assignee,
        secondary_assignee=parent_task.secondary_assignee,
        reviewer=parent_task.reviewer,
        planned_start_date=next_start,
        due_date=next_start + duration,
        estimated_hours=parent_task.estimated_hours,
        recommended_hours=getattr(parent_task, 'recommended_hours', None),
        is_mandatory=parent_task.is_mandatory,
        require_acknowledgement=getattr(parent_task, 'require_acknowledgement', False),
        # Recurrence metadata
        is_recurring=True,
        parent_series_id=parent_task.parent_series_id,
        occurrence_number=next_occurrence_number,
        # Fresh state
        status='created',
        completion_percentage=0,
        created_by=parent_task.created_by,
        last_updated_by=parent_task.last_updated_by,
    )
    new_task._skip_audit_signal = True
    new_task.save()

    # Clone the recurrence rule for this new occurrence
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

    # Update the rule occurrence count
    rule.occurrence_count = next_occurrence_number
    rule.save(update_fields=['occurrence_count'])

    return new_task


def sync_parent_task_from_action_items(task, actor=None):
    """
    Roll parent task progress/status up from its action items (subtasks).

    - Progress = average of non-cancelled/archived action-item completion %.
    - When every remaining action item is completed → parent becomes completed @ 100%.
    - When some progress exists and parent is still 'created' → move to in_progress.
    """
    from apps.tasks.models import Task, TaskStatus
    from django.utils import timezone

    if task is None:
        return None
    if getattr(task, '_skip_action_item_rollup', False):
        return task

    try:
        parent = Task.objects.select_related('completed_by').get(pk=task.pk if hasattr(task, 'pk') else task)
    except Task.DoesNotExist:
        return None

    active = list(
        parent.subtasks.exclude(status__in=[TaskStatus.CANCELLED, TaskStatus.ARCHIVED])
    )
    if not active:
        return parent

    total = len(active)
    completed_n = sum(
        1 for s in active
        if s.status == TaskStatus.COMPLETED or float(s.completion_percentage or 0) >= 100
    )
    avg_pct = sum(float(s.completion_percentage or 0) for s in active) / total
    # Prefer completion-count for final state; use average for in-progress feel
    pct = round(100.0 if completed_n == total else avg_pct, 2)

    old_status = parent.status
    new_status = old_status
    if completed_n == total:
        pct = 100.0
        new_status = TaskStatus.COMPLETED
    elif old_status == TaskStatus.COMPLETED and completed_n < total:
        new_status = TaskStatus.IN_PROGRESS
    elif pct > 0 and old_status == TaskStatus.CREATED:
        new_status = TaskStatus.IN_PROGRESS

    update_fields = []
    if float(parent.completion_percentage or 0) != pct:
        parent.completion_percentage = pct
        update_fields.append('completion_percentage')

    if new_status != old_status:
        parent.status = new_status
        update_fields.append('status')
        if new_status == TaskStatus.COMPLETED:
            parent.completed_by = actor or parent.completed_by or parent.last_updated_by
            parent.completion_date = timezone.now()
            update_fields.extend(['completed_by', 'completion_date'])
        elif old_status == TaskStatus.COMPLETED and parent.completion_date:
            parent.completion_date = None
            update_fields.append('completion_date')

    if actor is not None and hasattr(parent, 'last_updated_by'):
        parent.last_updated_by = actor
        update_fields.append('last_updated_by')

    if update_fields:
        # All action items already done — skip cascade that would re-save them
        if new_status == TaskStatus.COMPLETED and completed_n == total:
            parent._skip_subtask_cascade = True
        parent._skip_audit_signal = True
        parent.save(update_fields=list(dict.fromkeys(update_fields + ['updated_at'])))

    return parent


# ---------------------------------------------------------------------------
# Legacy alias kept for any code that still imports generate_recurring_tasks
# Now it only initialises the series; it does NOT pre-create occurrences.
# ---------------------------------------------------------------------------
def generate_recurring_tasks(task_id):
    """
    Initialises the recurring series for the given task.
    Future occurrences are created date-wise by the Celery beat job.
    """
    from apps.tasks.models import Task
    try:
        task = Task.objects.get(id=task_id)
    except Task.DoesNotExist:
        return
    if task.is_recurring and task.recurrence_rule:
        initialise_series(task)
