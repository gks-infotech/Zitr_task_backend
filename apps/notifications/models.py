"""
Notification model — in-app notifications for all role-relevant events.
Email notifications are stubbed for v1.
"""
from django.db import models
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class Priority(models.TextChoices):
    HIGH = 'high', 'High'
    MEDIUM = 'medium', 'Medium'
    LOW = 'low', 'Low'


class NotificationType(models.TextChoices):
    # Tasks
    TASK_ASSIGNED = 'task_assigned', 'Task Assigned'
    TASK_DUE_TOMORROW = 'task_due_tomorrow', 'Task Due Tomorrow'
    TASK_OVERDUE = 'task_overdue', 'Task Overdue'
    TASK_RESCHEDULED = 'task_rescheduled', 'Task Rescheduled'
    TASK_ON_HOLD = 'task_on_hold', 'Task On Hold'
    TASK_BLOCKED = 'task_blocked', 'Task Blocked'
    TASK_WAITING_CLIENT = 'task_waiting_client', 'Task Waiting for Client'
    TASK_ROUTED_REVIEWER = 'task_routed_reviewer', 'Task Routed to Reviewer'
    TASK_REJECTED = 'task_rejected', 'Task Rejected'
    TASK_REVIEW_APPROVED = 'task_review_approved', 'Task Fully Completed (Approved)'
    TASK_CANCELLED = 'task_cancelled', 'Task Cancelled'
    
    # Subtasks
    ADHOC_TASK_ASSIGNED = 'adhoc_task_assigned', 'Ad-hoc Task Assigned'
    SUBTASK_WAITING_CLIENT = 'subtask_waiting_client', 'Subtask Waiting for Client'
    
    # Stages
    STAGE_COMPLETED = 'stage_completed', 'Stage Completed'
    STAGE_DEADLINE_APPROACHING = 'stage_deadline_approaching', 'Stage Approaching Deadline'
    STAGE_OVERDUE = 'stage_overdue', 'Stage Overdue'
    
    # Follow-ups
    FOLLOW_UP_DUE_TODAY = 'follow_up_due_today', 'Follow-up Due Today'
    FOLLOW_UP_RESCHEDULED = 'follow_up_rescheduled', 'Follow-up Rescheduled'
    FOLLOW_UP_OVERDUE = 'follow_up_overdue', 'Follow-up Overdue'
    FOLLOW_UP_COMPLETED = 'follow_up_completed', 'Follow-up Completed'
    FOLLOW_UP_ASSIGNED = 'follow_up_assigned', 'Follow-up Assigned'
    
    # Comments & Reviews
    NEW_COMMENT = 'new_comment', 'New Comment on Task'
    COMMENT_MENTION = 'comment_mention', '@Mention in Comment'
    REVIEW_PENDING_REMINDER = 'review_pending_reminder', 'Review Pending Reminder'
    
    # Projects
    PROJECT_ASSIGNED = 'project_assigned', 'Project Assigned'
    PROJECT_DEADLINE_APPROACHING = 'project_deadline_approaching', 'Project Deadline Approaching'
    
    # General / Miscellaneous
    GENERAL = 'general', 'General'
    
    # Legacy/Existing options to prevent migration breakage if already used
    TASK_COMPLETED = 'task_completed', 'Task Completed'
    SUBTASK_ASSIGNED = 'subtask_assigned', 'Subtask Assigned'
    REVIEW_APPROVED = 'review_approved', 'Review Approved'
    REVIEW_REVISION = 'review_revision', 'Revision Needed'
    STATUS_CHANGED = 'status_changed', 'Status Changed'
    FOLLOW_UP_DUE = 'follow_up_due', 'Follow-up Due'
    ON_HOLD_SET = 'on_hold_set', 'Task Put On Hold'
    BLOCKED_SET = 'blocked_set', 'Task Blocked'
    PROJECT_STATUS_CHANGE = 'project_status_change', 'Project Status Changed'
    INVOICE_TRIGGER = 'invoice_trigger', 'Invoice Trigger'
    STAGE_DEADLINE_ALERT = 'stage_deadline_alert', 'Stage Deadline Alert'


class Notification(TimestampedModel):
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='notifications')
    recipient = models.ForeignKey('users.User', on_delete=models.CASCADE, related_name='notifications')
    notif_type = models.CharField(max_length=50, choices=NotificationType.choices)
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.LOW)
    title = models.CharField(max_length=500)
    body = models.TextField()
    # Optional link back to the triggering object
    object_type = models.CharField(max_length=100, blank=True)
    object_id = models.UUIDField(null=True, blank=True)
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    # Email stub
    email_sent = models.BooleanField(default=False)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.notif_type}] → {self.recipient.full_name}: {self.title}"
