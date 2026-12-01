"""
Personal Task model — Fully isolated, private to logged-in user.
Zero connections to Projects, Tasks, Stages, Workflows, Reports, or Dashboards.
"""
import uuid
from django.db import models
from zitrflow_backend.base_models import TimestampedModel
from apps.tasks.models import RecurrenceRule


class PersonalTask(TimestampedModel):
    """
    Private to the logged-in user only.
    Not visible to Manager, Admin, or anyone else.
    No notifications, no activity log, no audit trail.
    """
    user = models.ForeignKey('users.User', on_delete=models.CASCADE, related_name='personal_tasks')
    title = models.CharField(max_length=500)
    notes = models.TextField(blank=True)
    priority = models.CharField(
        max_length=10,
        choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')],
        null=True, blank=True
    )
    due_date = models.DateField(null=True, blank=True)
    is_completed = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)
    is_recurring = models.BooleanField(default=False)
    recurrence_rule = models.OneToOneField(
        RecurrenceRule, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='personal_task'
    )
    parent_series_id = models.UUIDField(null=True, blank=True)
    occurrence_number = models.PositiveIntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)  # manual sort

    class Meta:
        ordering = ['is_completed', 'order', '-created_at']

    def __str__(self):
        return self.title
