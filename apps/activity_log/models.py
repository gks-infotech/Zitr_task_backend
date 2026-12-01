"""
AuditEntry model — tamper-proof, immutable activity log.
Retain minimum 2 years. No update/delete endpoints ever.
"""
from django.db import models
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class AuditEntry(TimestampedModel):

    class Visibility(models.TextChoices):
        ACTIVITY_FEED = 'activity_feed', 'Activity Feed'
        FULL_AUDIT    = 'full_audit',    'Full Audit Trail'

    # ── Core ──────────────────────────────────────────────────────────────────
    company     = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='audit_entries')
    actor       = models.ForeignKey('users.User', on_delete=models.PROTECT, related_name='audit_entries')
    action      = models.CharField(max_length=100)   # 'created', 'updated', 'deleted', 'status_changed', …
    ip_address  = models.GenericIPAddressField(null=True, blank=True)

    # ── Object ────────────────────────────────────────────────────────────────
    object_type = models.CharField(max_length=100)   # 'Task', 'Project', 'ProductType', 'WorkflowTemplate', …
    object_id   = models.CharField(max_length=255)   # UUID or int stored as string (was UUIDField — widened)
    object_repr = models.CharField(max_length=500)   # Human-readable name at time of log

    # ── Project context ───────────────────────────────────────────────────────
    parent_project_id   = models.CharField(max_length=255, null=True, blank=True)
    parent_project_name = models.CharField(max_length=500, null=True, blank=True)

    # ── Field-level diff ──────────────────────────────────────────────────────
    field_changed  = models.CharField(max_length=200, null=True, blank=True)  # e.g. "Status", "Due Date"
    previous_value = models.JSONField(null=True, blank=True)   # structured: value before change
    new_value      = models.JSONField(null=True, blank=True)   # structured: value after change

    # ── Legacy full-snapshot blobs (kept for back-compat) ─────────────────────
    before_value = models.JSONField(null=True, blank=True)
    after_value  = models.JSONField(null=True, blank=True)

    # ── Additional context ────────────────────────────────────────────────────
    change_reason     = models.TextField(null=True, blank=True)   # On Hold/Reschedule/Cancellation reason
    reschedule_count  = models.PositiveIntegerField(null=True, blank=True)  # 1st, 2nd, 3rd … reschedule
    revision_count    = models.PositiveIntegerField(null=True, blank=True)  # which revision cycle

    # ── Visibility ────────────────────────────────────────────────────────────
    visibility = models.CharField(
        max_length=20,
        choices=Visibility.choices,
        default=Visibility.FULL_AUDIT,
    )

    # ── Misc ──────────────────────────────────────────────────────────────────
    metadata = models.JSONField(default=dict)

    objects = TenantScopedManager()

    class Meta:
        # NO update or delete permissions — only add and view
        default_permissions = ('add', 'view')
        ordering = ['-created_at']
        verbose_name = 'Audit Entry'
        verbose_name_plural = 'Audit Entries'
        indexes = [
            models.Index(fields=['company', '-created_at']),
            models.Index(fields=['company', 'object_type', 'object_id']),
            models.Index(fields=['company', 'action']),
            models.Index(fields=['company', 'visibility']),
        ]

    def __str__(self):
        return f"{self.actor.full_name} {self.action} {self.object_type}:{self.object_id}"
