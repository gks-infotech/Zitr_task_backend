"""
Comment model — BRD v4.1 full implementation.
Supports threaded replies, soft deletes, and polymorphic linking.
"""
from django.db import models
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class CommentType(models.TextChoices):
    GENERAL = 'general', 'General Comment'
    FOLLOWUP = 'followup', 'Follow-up'


class CommentPurpose(models.TextChoices):
    GENERAL = 'general', 'General'
    STATUS_UPDATE = 'status_update', 'Status Update'
    BLOCKER = 'blocker', 'Blocker'
    REVIEW = 'review', 'Review'
    CLIENT_FEEDBACK = 'client_feedback', 'Client Feedback'


class Comment(TimestampedModel):
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='comments'
    )
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='comments',
    )
    author = models.ForeignKey(
        'users.User', on_delete=models.PROTECT, related_name='comments'
    )

    # ── Polymorphic link ──────────────────────────────────────────────────────
    # Task, Subtask, FollowUp, etc.
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.UUIDField(db_index=True)
    content_object = GenericForeignKey('content_type', 'object_id')

    # ── Hierarchy & Grouping ──────────────────────────────────────────────────
    parent = models.ForeignKey(
        'self', on_delete=models.CASCADE, null=True, blank=True,
        related_name='replies', help_text='For threaded replies'
    )
    project = models.ForeignKey(
        'projects.Project', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='all_comments', help_text='Denormalized for global Comments view grouping'
    )
    task = models.ForeignKey(
        'tasks.Task', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='all_comments',
        help_text='Denormalized task the comment belongs to (task itself, subtask parent, or follow-up target)'
    )

    # ── Classification ────────────────────────────────────────────────────────
    comment_type = models.CharField(
        max_length=20, choices=CommentType.choices, default=CommentType.GENERAL, db_index=True
    )
    purpose = models.CharField(
        max_length=30, choices=CommentPurpose.choices, default=CommentPurpose.GENERAL
    )

    # ── Content ───────────────────────────────────────────────────────────────
    body = models.TextField(help_text='Rich text (HTML/Markdown)')
    mentions = models.ManyToManyField(
        'users.User', related_name='mentioned_in_comments', blank=True
    )
    
    # ── Status ────────────────────────────────────────────────────────────────
    is_edited = models.BooleanField(default=False)
    edited_at = models.DateTimeField(null=True, blank=True)
    
    is_deleted = models.BooleanField(
        default=False, help_text='Soft delete to preserve thread hierarchy'
    )

    objects = TenantScopedManager()

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        if self.is_deleted:
            return f"[Deleted] by {self.author.full_name}"
        return f"{self.author.full_name}: {self.body[:50]}"
