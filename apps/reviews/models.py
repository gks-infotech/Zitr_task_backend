"""
Review model — BRD v4.1 full implementation.
Quality gate for task/subtask completion.
When assignee marks task complete (under_review), a Review is auto-created.
"""
import uuid
from django.db import models
from django.utils import timezone
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class ReviewStatus(models.TextChoices):
    PENDING = 'pending', 'Pending'
    UNDER_REVIEW = 'under_review', 'Under Review'
    APPROVED = 'approved', 'Approved'
    REJECTED = 'rejected', 'Rejected'
    CLOSED = 'closed', 'Closed'


class ReviewOutcome(models.TextChoices):
    PENDING = 'pending', 'Pending'
    APPROVED = 'approved', 'Approved'
    REJECTED = 'rejected', 'Rejected / Revision Needed'


class Review(TimestampedModel):
    """
    One Review record = one review cycle.
    Each revision creates a new Review with round_number incremented.
    """
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='reviews'
    )
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='reviews',
    )

    # ── Identity ─────────────────────────────────────────────────────────────
    review_code = models.CharField(max_length=30, blank=True, db_index=True)

    # ── Linked work item ──────────────────────────────────────────────────────
    task = models.ForeignKey(
        'tasks.Task', on_delete=models.CASCADE,
        related_name='reviews', null=True, blank=True
    )
    subtask = models.ForeignKey(
        'tasks.Subtask', on_delete=models.CASCADE,
        related_name='reviews', null=True, blank=True
    )

    # ── People ────────────────────────────────────────────────────────────────
    reviewer = models.ForeignKey(
        'users.User', on_delete=models.PROTECT,
        related_name='conducted_reviews', null=True, blank=True
    )
    review_requested_by = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='submitted_for_reviews',
        help_text='Assignee who submitted the work for review'
    )
    review_completed_by = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='completed_reviews'
    )
    closed_by = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='closed_reviews'
    )

    # ── Status & Outcome ──────────────────────────────────────────────────────
    status = models.CharField(
        max_length=20, choices=ReviewStatus.choices,
        default=ReviewStatus.PENDING
    )
    outcome = models.CharField(
        max_length=20, choices=ReviewOutcome.choices,
        default=ReviewOutcome.PENDING
    )

    # ── Review content ────────────────────────────────────────────────────────
    notes = models.TextField(blank=True, help_text='General review notes')
    rejection_reason = models.TextField(
        blank=True, help_text='Mandatory when outcome=rejected'
    )
    quality_score = models.DecimalField(
        max_digits=4, decimal_places=1,
        null=True, blank=True,
        help_text='Score from 1.0 to 10.0'
    )

    # ── Checklist ─────────────────────────────────────────────────────────────
    checklist = models.ForeignKey(
        'product_types.ChecklistRepository', on_delete=models.SET_NULL,
        null=True, blank=True
    )
    checklist_responses = models.JSONField(
        default=dict, help_text='{item_text: bool}'
    )

    # ── Revision tracking ─────────────────────────────────────────────────────
    round_number = models.PositiveIntegerField(
        default=1, help_text='1st, 2nd, 3rd… review cycle'
    )

    # ── Timestamps ────────────────────────────────────────────────────────────
    review_requested_date = models.DateTimeField(
        null=True, blank=True, help_text='When task was submitted for review'
    )
    review_completed_date = models.DateTimeField(
        null=True, blank=True, help_text='When reviewer submitted their decision'
    )
    closed_date = models.DateTimeField(null=True, blank=True)

    # ── Time tracking ─────────────────────────────────────────────────────────
    time_taken_minutes = models.PositiveIntegerField(
        default=0, help_text='Duration from requested → completed'
    )

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        item = self.task.title if self.task_id else (self.subtask.title if self.subtask_id else 'Unknown')
        return f"[{self.review_code}] Review #{self.round_number} — {item} — {self.status}"

    def save(self, *args, **kwargs):
        # Auto-generate review code on first save
        if not self.review_code:
            year = timezone.now().year
            last = Review.objects.filter(
                company=self.company,
                review_code__startswith=f'REV-{year}-'
            ).count()
            self.review_code = f'REV-{year}-{str(last + 1).zfill(4)}'
        super().save(*args, **kwargs)


class ReviewComment(TimestampedModel):
    """
    Comments added by the reviewer during a review cycle.
    Separate from task-level comments.
    """
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='review_comments'
    )
    review = models.ForeignKey(
        Review, on_delete=models.CASCADE, related_name='comments'
    )
    author = models.ForeignKey(
        'users.User', on_delete=models.PROTECT, related_name='review_comments'
    )
    body = models.TextField()

    objects = TenantScopedManager()

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Comment by {self.author.full_name} on {self.review.review_code}"
