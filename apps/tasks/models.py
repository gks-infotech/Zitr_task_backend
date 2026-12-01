"""
Task, Subtask, PersonalTask, and RecurrenceRule models.
This is the heart of Zitr Task's execution engine.
"""
import re
import uuid
from django.db import models
from django.contrib.contenttypes.fields import GenericRelation
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


def _sanitize_code_prefix(title: str, fallback: str = 'TSK') -> str:
    """Alphanumeric-only prefix (no spaces), up to 3 chars — matches frontend entityCodes."""
    cleaned = re.sub(r'[^A-Z0-9]', '', (title or '').upper())
    if len(cleaned) >= 3:
        return cleaned[:3]
    if cleaned:
        return (cleaned + fallback)[:3]
    return fallback[:3]


class TaskStatus(models.TextChoices):
    CREATED = 'created', 'Created'
    IN_PROGRESS = 'in_progress', 'In Progress'
    ON_HOLD = 'on_hold', 'On Hold'
    BLOCKED = 'blocked', 'Blocked'
    WAITING_FOR_CLIENT = 'waiting_for_client', 'Waiting for Client'
    UNDER_REVIEW = 'under_review', 'Under Review'
    REVISION_NEEDED = 'revision_needed', 'Revision Needed'
    COMPLETED = 'completed', 'Completed'
    CANCELLED = 'cancelled', 'Cancelled'
    ARCHIVED = 'archived', 'Archived'


TERMINAL_STATUSES = {TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.ARCHIVED}
TIME_LOGGABLE_STATUSES = {
    TaskStatus.IN_PROGRESS, TaskStatus.ON_HOLD, TaskStatus.BLOCKED,
    TaskStatus.WAITING_FOR_CLIENT, TaskStatus.REVISION_NEEDED
}


class Priority(models.TextChoices):
    LOW = 'low', 'Low'
    MEDIUM = 'medium', 'Medium'
    HIGH = 'high', 'High'
    CRITICAL = 'critical', 'Critical'


class RecurrenceRule(TimestampedModel):
    """
    Phone-alarm recurrence model — every occurrence is a brand-new record.
    Editing one instance never affects the rest of the series.
    """
    class RepeatType(models.TextChoices):
        DAILY = 'daily', 'Daily'
        WEEKLY = 'weekly', 'Weekly'
        MONTHLY = 'monthly', 'Monthly'
        CUSTOM = 'custom', 'Custom'

    class EndType(models.TextChoices):
        NEVER = 'never', 'Never'
        AFTER_N = 'after_n', 'After N Times'
        ON_DATE = 'on_date', 'On a Date'

    class CustomUnit(models.TextChoices):
        DAYS = 'days', 'Days'
        WEEKS = 'weeks', 'Weeks'
        MONTHS = 'months', 'Months'

    repeat_type = models.CharField(max_length=10, choices=RepeatType.choices)
    days_of_week = models.JSONField(default=list, help_text='[0=Mon, 1=Tue, ..., 6=Sun]')
    days_of_month = models.JSONField(default=list, help_text='List of dates, e.g. [1, 15, 28]')
    custom_interval = models.PositiveIntegerField(null=True, blank=True)
    custom_interval_unit = models.CharField(max_length=10, choices=CustomUnit.choices, null=True, blank=True)
    end_type = models.CharField(max_length=10, choices=EndType.choices, default=EndType.NEVER)
    end_after_count = models.PositiveIntegerField(null=True, blank=True)
    end_on_date = models.DateField(null=True, blank=True)
    occurrence_count = models.PositiveIntegerField(default=0)
    is_paused = models.BooleanField(default=False)
    is_ended = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.repeat_type} recurrence"


class Task(TimestampedModel):
    """
    Core task model supporting both Spine A (task-based) and Spine B (workflow-based).
    Tasks expand inline on click — they do not open a new page.
    """
    class TaskType(models.TextChoices):
        PREDEFINED = 'predefined', 'Predefined'
        AD_HOC = 'ad_hoc', 'Ad-hoc'
        ADDITIONAL = 'additional', 'Additional Task'

    task_code = models.CharField(max_length=50, unique=True, null=True, blank=True)
    task_type = models.CharField(max_length=20, choices=TaskType.choices, default=TaskType.AD_HOC)
    is_additional = models.BooleanField(default=False, help_text="True if created as an additional task on a completed project")
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='tasks')
    project = models.ForeignKey(
        'projects.Project', on_delete=models.CASCADE, related_name='tasks',
        null=True, blank=True,
    )
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='tasks',
    )
    stage_instance = models.ForeignKey(
        'projects.StageInstance', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='tasks'
    )  # Spine B only
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True, help_text='"What To Do" — read before acting')
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=25, choices=TaskStatus.choices, default=TaskStatus.CREATED)
    assignee = models.ForeignKey('users.User', on_delete=models.PROTECT, related_name='assigned_tasks')
    secondary_assignee = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='secondary_assigned_tasks'
    )
    reviewer = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='review_tasks'
    )
    planned_start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    original_due_date = models.DateField(null=True, blank=True)
    actual_start_date = models.DateField(null=True, blank=True)
    actual_end_date = models.DateField(null=True, blank=True)
    completion_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    estimated_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    recommended_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    total_actual_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    task_time_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    revision_time_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    # Status-contextual fields
    on_hold_reason = models.ForeignKey(
        'product_types.StatusReason', on_delete=models.SET_NULL, null=True, blank=True
    )
    on_hold_reason_text = models.TextField(blank=True)
    blocked_reason = models.TextField(blank=True)
    blocked_reason_code = models.ForeignKey(
        'product_types.StatusReason', on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    cancellation_reason = models.TextField(blank=True)
    revision_notes = models.TextField(blank=True)
    revision_count = models.PositiveIntegerField(default=0)
    completion_notes = models.TextField(blank=True)
    # Rescheduling
    reschedule_date = models.DateField(null=True, blank=True)
    reschedule_comment = models.TextField(blank=True)
    reschedule_count = models.PositiveIntegerField(default=0)
    # Recurrence — phone-alarm model
    is_recurring = models.BooleanField(default=False)
    recurrence_rule = models.OneToOneField(
        RecurrenceRule, on_delete=models.SET_NULL, null=True, blank=True, related_name='task'
    )
    parent_series_id = models.UUIDField(null=True, blank=True, help_text='Groups all occurrences of a series')
    occurrence_number = models.PositiveIntegerField(null=True, blank=True)
    occurrence_total = models.PositiveIntegerField(null=True, blank=True)
    is_mandatory = models.BooleanField(default=True, help_text="Required for stage completion")
    
    completed_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='completed_tasks')
    completion_date = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_tasks_history')
    review_date = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='cancelled_tasks')
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_tasks')
    last_updated_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='updated_tasks')
    require_acknowledgement = models.BooleanField(default=False)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if self.task_code:
            self.task_code = re.sub(r'\s+', '', str(self.task_code).strip())
        if not self.task_code:
            prefix = _sanitize_code_prefix(self.title or '', 'TSK')
            count = Task.objects.count()
            self.task_code = f"{prefix}-{str(count + 1).zfill(3)}"

            while Task.objects.filter(task_code=self.task_code).exists():
                count += 1
                self.task_code = f"{prefix}-{str(count + 1).zfill(3)}"

        if self.completion_percentage is not None:
            if self.completion_percentage > 100:
                self.completion_percentage = 100
            elif self.completion_percentage < 0:
                self.completion_percentage = 0

        if not self.original_due_date and self.due_date:
            self.original_due_date = self.due_date
                
        super().save(*args, **kwargs)

    @property
    def is_terminal(self):
        return self.status in TERMINAL_STATUSES

    @property
    def can_log_time(self):
        return self.status in TIME_LOGGABLE_STATUSES

    @property
    def days_remaining(self):
        if not self.due_date:
            return None
        from django.utils import timezone
        delta = self.due_date - timezone.now().date()
        return delta.days

    @property
    def is_overdue(self):
        days = self.days_remaining
        return days is not None and days < 0 and not self.is_terminal


class Subtask(TimestampedModel):
    """Same status flow as Task; no review cycle of its own."""
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='subtasks')
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='subtasks')
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='subtasks',
    )
    subtask_code = models.CharField(max_length=50, unique=True, null=True, blank=True)
    title = models.CharField(max_length=500)
    description = models.TextField(blank=True)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=25, choices=TaskStatus.choices, default=TaskStatus.CREATED)
    assignee = models.ForeignKey('users.User', on_delete=models.PROTECT, null=True, blank=True, related_name='assigned_subtasks')
    planned_start_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    original_due_date = models.DateField(null=True, blank=True)
    estimated_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    completion_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    total_actual_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    on_hold_reason = models.ForeignKey(
        'product_types.StatusReason', on_delete=models.SET_NULL, null=True, blank=True
    )
    on_hold_reason_text = models.TextField(blank=True)
    blocked_reason = models.TextField(blank=True)
    blocked_reason_code = models.ForeignKey(
        'product_types.StatusReason', on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    cancellation_reason = models.TextField(blank=True)
    reschedule_date = models.DateField(null=True, blank=True)
    reschedule_comment = models.TextField(blank=True)
    reschedule_count = models.PositiveIntegerField(default=0)
    is_recurring = models.BooleanField(default=False)
    recurrence_rule = models.OneToOneField(
        RecurrenceRule, on_delete=models.SET_NULL, null=True, blank=True, related_name='subtask'
    )
    parent_series_id = models.UUIDField(null=True, blank=True)
    occurrence_number = models.PositiveIntegerField(null=True, blank=True)
    completed_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='completed_subtasks')
    completion_date = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_subtasks')
    last_updated_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='updated_subtasks')

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return self.title

    @property
    def project(self):
        return self.task.project if hasattr(self, 'task') and self.task else None

    @property
    def stage(self):
        return self.task.stage_instance if hasattr(self, 'task') and self.task else None

    def save(self, *args, **kwargs):
        if not self.original_due_date and self.due_date:
            self.original_due_date = self.due_date

        # Auto-generate Subtask Code (no spaces; unique sequence)
        if self.subtask_code:
            self.subtask_code = re.sub(r'\s+', '', str(self.subtask_code).strip())
        if not self.subtask_code:
            if self.title:
                prefix = _sanitize_code_prefix(self.title, 'SUB')
            elif self.task and self.task.task_code:
                parent_code = re.sub(r'\s+', '', str(self.task.task_code))
                prefix = f"{parent_code}-SUB"
            else:
                prefix = 'SUB'

            count = Subtask.objects.filter(task=self.task).count() if self.task_id else Subtask.objects.count()
            self.subtask_code = f"{prefix}-{str(count + 1).zfill(3)}"

            while Subtask.objects.filter(subtask_code=self.subtask_code).exists():
                count += 1
                self.subtask_code = f"{prefix}-{str(count + 1).zfill(3)}"
        
        # Default assignee and priority from parent task
        if self.task:
            if not self.assignee_id:
                self.assignee = self.task.assignee
            if not self.priority:
                self.priority = self.task.priority

        if self.completion_percentage is not None:
            if self.completion_percentage > 100:
                self.completion_percentage = 100
            elif self.completion_percentage < 0:
                self.completion_percentage = 0

        super().save(*args, **kwargs)


class TaskChecklist(TimestampedModel):
    """
    Execution instance of a checklist attached to a task.
    """
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE)
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='checklists')
    template = models.ForeignKey('product_types.ChecklistRepository', on_delete=models.SET_NULL, null=True, blank=True)
    name = models.CharField(max_length=255)
    is_mandatory = models.BooleanField(default=False)

    objects = TenantScopedManager()

    def __str__(self):
        return f"{self.task.title} - {self.name}"


class TaskChecklistItem(TimestampedModel):
    """
    Execution instance of a checklist item.
    """
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE)
    task_checklist = models.ForeignKey(TaskChecklist, on_delete=models.CASCADE, related_name='items')
    content = models.CharField(max_length=500)
    is_completed = models.BooleanField(default=False)
    completed_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='completed_task_checklist_items')
    completed_at = models.DateTimeField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['order', 'created_at']

    def __str__(self):
        return self.content
