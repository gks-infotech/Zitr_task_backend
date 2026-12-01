"""
FollowUp model — Full BRD v4.1 implementation.
Linkable to Project, Stage, Task, Subtask, Review, or standalone.
Auto-triggered when a Task/Subtask status changes to "Waiting for Client."
"""
import uuid
from django.db import models
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class FollowUpStatus(models.TextChoices):
    PENDING = 'pending', 'Pending'
    IN_PROGRESS = 'in_progress', 'In Progress'
    RESCHEDULED = 'rescheduled', 'Rescheduled'
    COMPLETED = 'completed', 'Completed'
    CANCELLED = 'cancelled', 'Cancelled'


class FollowUpPriority(models.TextChoices):
    LOW = 'low', 'Low'
    MEDIUM = 'medium', 'Medium'
    HIGH = 'high', 'High'
    CRITICAL = 'critical', 'Critical'


class FollowUpLinkedType(models.TextChoices):
    NONE = 'none', 'Standalone'
    PROJECT = 'project', 'Project'
    STAGE = 'stage', 'Stage'
    TASK = 'task', 'Task'
    SUBTASK = 'subtask', 'Subtask'
    REVIEW = 'review', 'Review'


class ReminderChoice(models.TextChoices):
    NO_REMINDER = 'none', 'No Reminder'
    AT_DUE_TIME = 'at_due_time', 'At Due Time'
    TWO_HOURS = '2h_before', '2 Hours Before'
    ONE_DAY = '1d_before', '1 Day Before'


class FollowUp(TimestampedModel):
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='follow_ups'
    )
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='follow_ups',
    )

    # --- Identity ---
    follow_up_code = models.CharField(max_length=30, blank=True, db_index=True)
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True)
    follow_up_type = models.ForeignKey(
        'product_types.ProductFollowUpType',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='follow_ups',
    )

    # --- Polymorphic link (nullable = standalone) ---
    linked_object_type = models.CharField(
        max_length=20, choices=FollowUpLinkedType.choices,
        default=FollowUpLinkedType.NONE
    )
    content_type = models.ForeignKey(
        ContentType, on_delete=models.SET_NULL, null=True, blank=True
    )
    object_id = models.UUIDField(null=True, blank=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    # --- Assignment ---
    assignee = models.ForeignKey(
        'users.User', on_delete=models.PROTECT,
        related_name='assigned_follow_ups'
    )
    created_by = models.ForeignKey(
        'users.User', on_delete=models.PROTECT,
        related_name='created_follow_ups', null=True, blank=True
    )
    last_modified_by = models.ForeignKey(
        'users.User', on_delete=models.PROTECT,
        related_name='modified_follow_ups', null=True, blank=True
    )

    # --- Scheduling ---
    priority = models.CharField(
        max_length=10, choices=FollowUpPriority.choices,
        default=FollowUpPriority.MEDIUM
    )
    due_date = models.DateField()
    due_time = models.TimeField(null=True, blank=True)
    reminder = models.CharField(
        max_length=20, choices=ReminderChoice.choices,
        default=ReminderChoice.NO_REMINDER
    )

    # --- Status ---
    status = models.CharField(
        max_length=20, choices=FollowUpStatus.choices,
        default=FollowUpStatus.PENDING
    )
    overdue_flag = models.BooleanField(default=False)

    # --- Reschedule ---
    reschedule_count = models.PositiveIntegerField(default=0)
    rescheduled_date = models.DateField(null=True, blank=True)
    reschedule_comment = models.TextField(blank=True)
    reschedule_history = models.JSONField(default=list)

    # --- Progress & Time Logs ---
    completion_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    total_actual_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)

    # --- Completion ---
    completion_notes = models.TextField(blank=True)
    completed_by = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='completed_follow_ups'
    )
    completed_date = models.DateTimeField(null=True, blank=True)

    # --- Cancellation ---
    cancellation_reason = models.TextField(blank=True)

    # --- Recurrence ---
    is_recurring = models.BooleanField(default=False)
    recurrence_rule = models.OneToOneField(
        'tasks.RecurrenceRule', on_delete=models.SET_NULL, null=True, blank=True, related_name='follow_up'
    )
    parent_series_id = models.UUIDField(null=True, blank=True, help_text='Groups all occurrences of a series')
    occurrence_number = models.PositiveIntegerField(null=True, blank=True)
    occurrence_total = models.PositiveIntegerField(null=True, blank=True)

    # --- Auto-trigger ---
    is_auto_triggered = models.BooleanField(default=False)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.follow_up_code}] {self.title}"

    def save(self, *args, **kwargs):
        import re
        # Keep client-provided codes; never introduce spaces.
        if self.follow_up_code:
            self.follow_up_code = re.sub(r'\s+', '', str(self.follow_up_code).strip().upper())
        # Auto-generate only when no code was supplied (e.g. recurrence occurrences).
        if not self.follow_up_code:
            from django.utils import timezone
            year = timezone.now().year
            last = FollowUp.objects.filter(
                company=self.company,
                follow_up_code__startswith=f'FU-{year}-'
            ).count()
            self.follow_up_code = f'FU-{year}-{str(last + 1).zfill(4)}'
        super().save(*args, **kwargs)
