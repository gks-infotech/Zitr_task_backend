"""
TimeLog model — Auto-created only. No manual entry screen ever.
A TimeLog record is created automatically every time a user saves a progress update.
"""
from django.db import models
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class TimeCategory(models.TextChoices):
    TASK_TIME = 'task_time', 'Task Time'
    REVISION_TIME = 'revision_time', 'Revision Time'
    SUBTASK_TIME = 'subtask_time', 'Subtask Time'
    FOLLOWUP_TIME = 'followup_time', 'Follow-up Time'


class TimeLog(TimestampedModel):
    """
    Auto-created only — no create/update/delete endpoints exposed.
    Auto-tagging rules:
    - Task status = In Progress → 'task_time'
    - Task status = Revision Needed → 'revision_time'
    - Logged on Subtask → 'subtask_time'
    - Logged on FollowUp → 'followup_time'
    """
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='time_logs')
    user = models.ForeignKey('users.User', on_delete=models.PROTECT, related_name='time_logs')
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='time_logs',
    )
    # Polymorphic link to parent object (Task / Subtask / FollowUp)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.UUIDField()
    content_object = GenericForeignKey('content_type', 'object_id')
    # Denormalized for reporting; null for standalone follow-ups with no project link
    project = models.ForeignKey(
        'projects.Project',
        on_delete=models.CASCADE,
        related_name='time_logs',
        null=True,
        blank=True,
    )
    stage = models.CharField(max_length=255, null=True, blank=True)
    hours_spent = models.DecimalField(max_digits=6, decimal_places=2)
    date_of_work = models.DateField()
    category = models.CharField(max_length=20, choices=TimeCategory.choices)
    notes = models.TextField(blank=True)
    task_status_at_log = models.CharField(max_length=25)  # snapshot of status when logged
    completion_percentage_at_log = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # snapshot
    round_number = models.PositiveIntegerField(default=1)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-date_of_work', '-created_at']

    def __str__(self):
        return f"{self.user.full_name} — {self.hours_spent}h on {self.date_of_work} [{self.category}]"
