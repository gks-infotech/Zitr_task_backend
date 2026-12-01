"""
Review serializers — BRD v4.1 full implementation.
"""
from rest_framework import serializers
from django.utils import timezone
from .models import Review, ReviewComment, ReviewStatus, ReviewOutcome


class ReviewCommentSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()
    author_initials = serializers.SerializerMethodField()

    class Meta:
        model = ReviewComment
        fields = [
            'id', 'review', 'author', 'author_name', 'author_initials',
            'body', 'created_at',
        ]
        read_only_fields = ('id', 'review', 'author', 'created_at')

    def get_author_name(self, obj):
        return obj.author.full_name if obj.author_id else None

    def get_author_initials(self, obj):
        return obj.author.initials if obj.author_id else '?'


class ReviewSerializer(serializers.ModelSerializer):
    # Nested task info (read-only)
    task_title = serializers.SerializerMethodField()
    task_code = serializers.SerializerMethodField()
    task_priority = serializers.SerializerMethodField()
    task_due_date = serializers.SerializerMethodField()
    task_assignee_name = serializers.SerializerMethodField()
    task_assignee_initials = serializers.SerializerMethodField()
    task_status = serializers.SerializerMethodField()
    project_name = serializers.SerializerMethodField()
    project_id = serializers.SerializerMethodField()
    stage_name = serializers.SerializerMethodField()

    # Subtask info
    subtask_title = serializers.SerializerMethodField()

    # People (read-only)
    reviewer_name = serializers.SerializerMethodField()
    reviewer_initials = serializers.SerializerMethodField()
    review_requested_by_name = serializers.SerializerMethodField()
    review_completed_by_name = serializers.SerializerMethodField()
    closed_by_name = serializers.SerializerMethodField()

    # Computed
    is_overdue = serializers.SerializerMethodField()
    checklist_items_completed = serializers.SerializerMethodField()
    checklist_total_items = serializers.SerializerMethodField()
    comment_count = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = [
            'id', 'review_code',
            # Work item
            'task', 'task_title', 'task_code', 'task_priority',
            'task_due_date', 'task_assignee_name', 'task_assignee_initials',
            'task_status', 'project_name', 'project_id', 'stage_name',
            'subtask', 'subtask_title',
            # People
            'reviewer', 'reviewer_name', 'reviewer_initials',
            'review_requested_by', 'review_requested_by_name',
            'review_completed_by', 'review_completed_by_name',
            'closed_by', 'closed_by_name',
            # Status & outcome
            'status', 'outcome',
            # Content
            'notes', 'rejection_reason', 'quality_score',
            'checklist', 'checklist_responses',
            'checklist_items_completed', 'checklist_total_items',
            # Revision
            'round_number',
            # Timestamps
            'review_requested_date', 'review_completed_date', 'closed_date',
            'time_taken_minutes',
            # Computed
            'is_overdue', 'comment_count',
            'created_at', 'updated_at',
        ]
        read_only_fields = (
            'id', 'review_code', 'company',
            'review_requested_by', 'review_completed_by', 'closed_by',
            'round_number', 'time_taken_minutes',
            'created_at', 'updated_at',
        )

    # ── Task info ─────────────────────────────────────────────────────────────

    def _task(self, obj):
        if obj.task_id:
            return obj.task
        if obj.subtask_id and obj.subtask.task_id:
            return obj.subtask.task
        return None

    def get_task_title(self, obj):
        t = self._task(obj)
        return t.title if t else None

    def get_task_code(self, obj):
        t = self._task(obj)
        return t.task_code if t else None

    def get_task_priority(self, obj):
        t = self._task(obj)
        return t.priority if t else None

    def get_task_due_date(self, obj):
        t = self._task(obj)
        return str(t.due_date) if t and t.due_date else None

    def get_task_assignee_name(self, obj):
        t = self._task(obj)
        return t.assignee.full_name if t and t.assignee_id else None

    def get_task_assignee_initials(self, obj):
        t = self._task(obj)
        return t.assignee.initials if t and t.assignee_id else None

    def get_task_status(self, obj):
        t = self._task(obj)
        return t.status if t else None

    def get_project_name(self, obj):
        t = self._task(obj)
        return t.project.name if t and t.project_id else None

    def get_project_id(self, obj):
        t = self._task(obj)
        return str(t.project_id) if t and t.project_id else None

    def get_stage_name(self, obj):
        t = self._task(obj)
        return str(t.stage_instance) if t and t.stage_instance_id else None

    def get_subtask_title(self, obj):
        return obj.subtask.title if obj.subtask_id else None

    # ── People ────────────────────────────────────────────────────────────────

    def get_reviewer_name(self, obj):
        return obj.reviewer.full_name if obj.reviewer_id else 'Unassigned'

    def get_reviewer_initials(self, obj):
        return obj.reviewer.initials if obj.reviewer_id else '?'

    def get_review_requested_by_name(self, obj):
        return obj.review_requested_by.full_name if obj.review_requested_by_id else None

    def get_review_completed_by_name(self, obj):
        return obj.review_completed_by.full_name if obj.review_completed_by_id else None

    def get_closed_by_name(self, obj):
        return obj.closed_by.full_name if obj.closed_by_id else None

    # ── Computed ──────────────────────────────────────────────────────────────

    def get_is_overdue(self, obj):
        if obj.task_id and obj.task.due_date:
            from django.utils import timezone
            return obj.task.due_date < timezone.now().date() and obj.status not in (
                ReviewStatus.APPROVED, ReviewStatus.CLOSED
            )
        return False

    def get_checklist_items_completed(self, obj):
        if obj.checklist_responses:
            return sum(1 for v in obj.checklist_responses.values() if v)
        return 0

    def get_checklist_total_items(self, obj):
        return len(obj.checklist_responses) if obj.checklist_responses else 0

    def get_comment_count(self, obj):
        if hasattr(obj, 'annotated_comment_count'):
            return int(obj.annotated_comment_count or 0)
        return obj.comments.count()

    # ── Validation ────────────────────────────────────────────────────────────

    def validate_quality_score(self, value):
        if value is not None and not (1 <= float(value) <= 10):
            raise serializers.ValidationError('Quality score must be between 1.0 and 10.0')
        return value


class ReviewOptionSerializer(serializers.ModelSerializer):
    """Minimal review row for dropdowns / pickers / filter facets."""
    task_title = serializers.SerializerMethodField()
    reviewer_name = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = ('id', 'review_code', 'status', 'task', 'task_title', 'reviewer', 'reviewer_name')
        read_only_fields = fields

    def get_task_title(self, obj):
        if obj.task_id:
            return obj.task.title
        if obj.subtask_id and obj.subtask.task_id:
            return obj.subtask.task.title
        return None

    def get_reviewer_name(self, obj):
        return obj.reviewer.full_name if obj.reviewer_id else None


class ReviewListSerializer(ReviewSerializer):
    """Lean review LIST: omit checklist blobs unless include_checklist=true."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_checklist'):
            self.fields.pop('checklist', None)
            self.fields.pop('checklist_responses', None)
