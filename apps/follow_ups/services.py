"""
Follow-Up Recurrence Service

Mirrors the pattern from apps/tasks/services.py and apps/personal_tasks/services.py
but operates on FollowUp.

Design principle (updated):
  At creation time, ALL future occurrences are pre-generated immediately via
  `generate_all_follow_up_occurrences()`.  This makes the feature work without
  requiring Celery to be running (important for dev environments).

  The Celery beat job (`tasks.spawn_due_recurring_tasks`) still calls
  `maybe_spawn_next_follow_up_occurrence` for NEVER-ending series so that new
  occurrences keep being appended indefinitely as time passes.
"""
import uuid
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


def initialise_follow_up_series(follow_up):
    """
    Called once when a recurring FollowUp is first saved.
    Sets parent_series_id and occurrence_number = 1.
    Does NOT create future occurrences — those are spawned by
    generate_all_follow_up_occurrences() at creation time.
    """
    if follow_up.parent_series_id:
        return  # Already initialised

    follow_up.parent_series_id = uuid.uuid4()
    follow_up.occurrence_number = 1
    follow_up.save(update_fields=['parent_series_id', 'occurrence_number'])


def generate_all_follow_up_occurrences(parent_follow_up):
    """
    Pre-generates ALL future occurrences for a recurring FollowUp at creation time.
    Called immediately after the first occurrence is created and the series is initialised.

    For 'never' end_type: generates up to 365 occurrences (1-year safety cap).
    For 'after_n' end_type: generates exactly end_after_count - 1 more occurrences.
    For 'on_date' end_type: generates occurrences up to the end date.

    Returns a list of newly created FollowUp instances.
    """
    from apps.follow_ups.models import FollowUp
    from apps.tasks.models import RecurrenceRule

    if not parent_follow_up.is_recurring or not parent_follow_up.recurrence_rule:
        return []

    rule = parent_follow_up.recurrence_rule

    if rule.is_paused or rule.is_ended:
        return []

    # Ensure series is initialised first
    if not parent_follow_up.parent_series_id:
        initialise_follow_up_series(parent_follow_up)

    base_date = parent_follow_up.due_date
    if base_date is None:
        return []

    # Determine max occurrences to generate
    if rule.end_type == RecurrenceRule.EndType.AFTER_N and rule.end_after_count:
        # Total = end_after_count; occurrence_number=1 already exists, generate the rest
        max_additional = max(0, rule.end_after_count - 1)
    else:
        # 'never' or 'on_date' — cap at 365 to avoid runaway generation
        max_additional = 365

    created_occurrences = []
    current_occurrence_number = parent_follow_up.occurrence_number or 1

    for _ in range(max_additional):
        next_date = _compute_next_date(rule, base_date)
        if next_date is None:
            break  # Hit end_on_date cap or unsupported rule

        current_occurrence_number += 1

        # Guard: do not double-create
        if FollowUp.objects.filter(
            parent_series_id=parent_follow_up.parent_series_id,
            occurrence_number=current_occurrence_number
        ).exists():
            base_date = next_date
            continue

        new_follow_up = FollowUp(
            company=parent_follow_up.company,
            branch=parent_follow_up.branch,
            title=parent_follow_up.title,
            description=parent_follow_up.description,
            linked_object_type=parent_follow_up.linked_object_type,
            content_type=parent_follow_up.content_type,
            object_id=parent_follow_up.object_id,
            assignee=parent_follow_up.assignee,
            created_by=parent_follow_up.created_by,
            last_modified_by=parent_follow_up.last_modified_by,
            priority=parent_follow_up.priority,
            due_date=next_date,
            due_time=parent_follow_up.due_time,
            reminder=parent_follow_up.reminder,
            # Recurrence metadata
            is_recurring=True,
            parent_series_id=parent_follow_up.parent_series_id,
            occurrence_number=current_occurrence_number,
            occurrence_total=rule.end_after_count if rule.end_type == RecurrenceRule.EndType.AFTER_N else None,
            # Fresh state
            status='pending',
            completion_percentage=0,
        )
        new_follow_up.save()

        # Clone the recurrence rule for each occurrence so editing one doesn't affect others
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
        new_follow_up.recurrence_rule = new_rule
        new_follow_up.save(update_fields=['recurrence_rule'])

        created_occurrences.append(new_follow_up)
        base_date = next_date

    # Update parent's occurrence_total
    if rule.end_type == RecurrenceRule.EndType.AFTER_N and rule.end_after_count:
        parent_follow_up.occurrence_total = rule.end_after_count
        parent_follow_up.save(update_fields=['occurrence_total'])

    logger.info(
        f'[FollowUpRecurring] Pre-generated {len(created_occurrences)} occurrences '
        f'for series {parent_follow_up.parent_series_id} starting from {parent_follow_up.due_date}'
    )

    return created_occurrences


def maybe_spawn_next_follow_up_occurrence(parent_follow_up):
    """
    Called by the daily Celery beat task for FollowUp instances.

    Handles NEVER-ending series that need indefinite forward generation:
    For finite series (after_n / on_date), all occurrences are already pre-generated
    at creation time — this function acts as a safety net / catch-up mechanism.

    A new occurrence is created if and only if:
      1. The follow-up is_recurring and has a valid recurrence_rule.
      2. The rule is not paused or ended.
      3. The next computed date is today or in the past (catch-up logic).
      4. No follow-up in the same series with the same occurrence_number already exists.

    Returns the newly created FollowUp or None.
    """
    from apps.follow_ups.models import FollowUp
    from apps.tasks.models import RecurrenceRule

    if not parent_follow_up.is_recurring or not parent_follow_up.recurrence_rule:
        return None

    rule = parent_follow_up.recurrence_rule

    if rule.is_paused or rule.is_ended:
        return None

    # Ensure series is initialised
    if not parent_follow_up.parent_series_id:
        initialise_follow_up_series(parent_follow_up)

    # Find the most recent occurrence in this series
    series_items = (
        FollowUp.objects
        .filter(parent_series_id=parent_follow_up.parent_series_id)
        .exclude(due_date__isnull=True)
        .order_by('-occurrence_number')
    )

    if not series_items.exists():
        return None

    latest = series_items.first()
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

    # FIXED: Allow catch-up — spawn if next_due is today OR already passed
    if next_due > today:
        return None  # Future occurrence, not yet due

    next_occurrence_number = current_occurrence_number + 1

    # Guard: do not double-create
    if FollowUp.objects.filter(
        parent_series_id=parent_follow_up.parent_series_id,
        occurrence_number=next_occurrence_number
    ).exists():
        return None

    # Clone the parent follow-up for the new occurrence
    new_follow_up = FollowUp(
        company=parent_follow_up.company,
        branch=parent_follow_up.branch,
        title=parent_follow_up.title,
        description=parent_follow_up.description,
        linked_object_type=parent_follow_up.linked_object_type,
        content_type=parent_follow_up.content_type,
        object_id=parent_follow_up.object_id,
        assignee=parent_follow_up.assignee,
        created_by=parent_follow_up.created_by,
        last_modified_by=parent_follow_up.last_modified_by,
        priority=parent_follow_up.priority,
        due_date=next_due,
        due_time=parent_follow_up.due_time,
        reminder=parent_follow_up.reminder,
        # Recurrence metadata
        is_recurring=True,
        parent_series_id=parent_follow_up.parent_series_id,
        occurrence_number=next_occurrence_number,
        # Fresh state
        status='pending',
        completion_percentage=0,
    )
    new_follow_up.save()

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
    new_follow_up.recurrence_rule = new_rule
    new_follow_up.save(update_fields=['recurrence_rule'])

    # Update rule occurrence count
    rule.occurrence_count = next_occurrence_number
    rule.save(update_fields=['occurrence_count'])

    logger.info(
        f'[FollowUpRecurring] Created occurrence #{next_occurrence_number} '
        f'for series {parent_follow_up.parent_series_id} → FollowUp {new_follow_up.follow_up_code}'
    )

    return new_follow_up


def delete_follow_up_with_scope(follow_up, scope='this', start_date=None, end_date=None):
    """
    Delete a follow-up with Google Calendar-style recurrence scopes:

      - this / this_event: delete only the selected occurrence
      - this_and_following: delete this occurrence and all later ones; end the series
      - all / all_events: delete every non-completed occurrence in the series; end the series
      - custom_date_range: delete series occurrences with due_date in [start_date, end_date]

    Returns dict: { deleted: int, scope: str, series_ended: bool }.
    Raises ValueError for invalid scope/dates or completed primary instance.
    """
    from datetime import datetime, timedelta
    from django.db import transaction
    from apps.follow_ups.models import FollowUp, FollowUpStatus
    from apps.tasks.models import RecurrenceRule

    if follow_up.status == FollowUpStatus.COMPLETED:
        raise ValueError('Completed follow-ups cannot be deleted.')

    normalized = (scope or 'this').strip().lower().replace('-', '_').replace(' ', '_')
    aliases = {
        'this': 'this',
        'this_event': 'this',
        'this_only': 'this',
        'today_only': 'this',
        'this_and_following': 'this_and_following',
        'this_and_following_events': 'this_and_following',
        'following_events': 'this_and_following',
        'this_and_future': 'this_and_following',
        'all': 'all',
        'all_events': 'all',
        'entire_series': 'all',
        'custom': 'custom_date_range',
        'custom_date_range': 'custom_date_range',
        'custom_range': 'custom_date_range',
    }
    scope_key = aliases.get(normalized)
    if not scope_key:
        raise ValueError(
            f'Invalid delete_scope "{scope}". '
            'Use this, this_and_following, all, or custom_date_range.'
        )

    def _parse_date(value, field_name):
        if value is None or value == '':
            return None
        if hasattr(value, 'year'):
            return value
        text = str(value).strip()[:10]
        try:
            return datetime.strptime(text, '%Y-%m-%d').date()
        except ValueError as exc:
            raise ValueError(f'Invalid {field_name}. Use YYYY-MM-DD.') from exc

    is_series = bool(
        follow_up.parent_series_id
        or follow_up.is_recurring
        or follow_up.recurrence_rule_id
    )

    def _end_rule(rule, end_before_date=None):
        if not rule:
            return
        rule.is_ended = True
        if end_before_date is not None:
            rule.end_type = RecurrenceRule.EndType.ON_DATE
            rule.end_on_date = end_before_date
        rule.save()

    def _delete_queryset(qs):
        deletable = qs.exclude(status=FollowUpStatus.COMPLETED)
        # Always allow deleting the selected (non-completed) instance.
        ids = list(deletable.values_list('pk', flat=True))
        if follow_up.pk not in ids and follow_up.status != FollowUpStatus.COMPLETED:
            # Selected may already be in qs; if filtered out by exclude, skip.
            pass
        rule_ids = list(
            FollowUp.objects.filter(pk__in=ids)
            .exclude(recurrence_rule_id__isnull=True)
            .values_list('recurrence_rule_id', flat=True)
        )
        deleted = FollowUp.objects.filter(pk__in=ids).count()
        FollowUp.objects.filter(pk__in=ids).delete()
        if rule_ids:
            RecurrenceRule.objects.filter(id__in=rule_ids).delete()
        return deleted

    # Non-series or single-event scope: delete only this row.
    if (not is_series or not follow_up.parent_series_id) and scope_key != 'custom_date_range':
        follow_up.delete()
        return {'deleted': 1, 'scope': 'this', 'series_ended': False}

    if scope_key == 'this':
        follow_up.delete()
        return {'deleted': 1, 'scope': 'this', 'series_ended': False}

    series_id = follow_up.parent_series_id
    if not series_id:
        # Recurring flag without series id — safest fallback is single delete.
        follow_up.delete()
        return {'deleted': 1, 'scope': 'this', 'series_ended': False}

    with transaction.atomic():
        series_qs = FollowUp.objects.filter(
            company=follow_up.company,
            parent_series_id=series_id,
        ).select_related('recurrence_rule')

        if scope_key == 'custom_date_range':
            start = _parse_date(start_date, 'start_date')
            end = _parse_date(end_date, 'end_date')
            if not start or not end:
                raise ValueError('start_date and end_date are required for custom_date_range.')
            if end < start:
                raise ValueError('end_date cannot be earlier than start_date.')

            targets = series_qs.filter(due_date__gte=start, due_date__lte=end)
            deleted = _delete_queryset(targets)

            # If no future pending occurrences remain, end the series.
            still_active = series_qs.filter(
                due_date__gt=end,
            ).exclude(status=FollowUpStatus.COMPLETED).exists()
            earlier_pending = series_qs.filter(
                due_date__lt=start,
            ).exclude(status=FollowUpStatus.COMPLETED)

            if not still_active:
                for item in earlier_pending.select_related('recurrence_rule'):
                    _end_rule(item.recurrence_rule, end_before_date=start - timedelta(days=1))
                    FollowUp.objects.filter(pk=item.pk).update(is_recurring=False)
                FollowUp.objects.filter(
                    company=follow_up.company,
                    parent_series_id=series_id,
                    status=FollowUpStatus.COMPLETED,
                ).update(is_recurring=False)

            return {
                'deleted': deleted,
                'scope': 'custom_date_range',
                'series_ended': not still_active,
            }

        if scope_key == 'this_and_following':
            if follow_up.occurrence_number is not None:
                targets = series_qs.filter(occurrence_number__gte=follow_up.occurrence_number)
            else:
                targets = series_qs.filter(due_date__gte=follow_up.due_date)

            remaining = series_qs.exclude(pk__in=list(targets.values_list('pk', flat=True)))
            end_before = follow_up.due_date - timedelta(days=1) if follow_up.due_date else None

            for item in remaining:
                _end_rule(item.recurrence_rule, end_before)
                if item.is_recurring:
                    FollowUp.objects.filter(pk=item.pk).update(is_recurring=False)

            deleted = _delete_queryset(targets)
            return {'deleted': deleted, 'scope': 'this_and_following', 'series_ended': True}

        # all
        for item in series_qs:
            _end_rule(item.recurrence_rule)

        deleted = _delete_queryset(series_qs)
        FollowUp.objects.filter(
            company=follow_up.company,
            parent_series_id=series_id,
        ).update(is_recurring=False)

        return {'deleted': deleted, 'scope': 'all', 'series_ended': True}
