from __future__ import annotations

from rest_framework import serializers
from .models import Notification


def _normalize_object_type(raw):
    return (
        str(raw or '')
        .strip()
        .lower()
        .replace('-', '_')
        .replace(' ', '_')
    )


def _canonical_entity_type(object_type, notif_type):
    ot = _normalize_object_type(object_type)
    aliases = {
        'task': 'task',
        'tasks': 'task',
        'subtask': 'subtask',
        'subtasks': 'subtask',
        'project': 'project',
        'projects': 'project',
        'followup': 'followup',
        'follow_up': 'followup',
        'followups': 'followup',
        'follow_ups': 'followup',
        'review': 'review',
        'reviews': 'review',
        'stage': 'stage',
        'stageinstance': 'stage',
        'stage_instance': 'stage',
        'stages': 'stage',
    }
    if ot in aliases:
        return aliases[ot]

    nt = _normalize_object_type(notif_type)
    if nt.startswith('subtask_'):
        return 'subtask'
    if nt.startswith('follow_up_') or nt.startswith('followup_'):
        return 'followup'
    if nt.startswith('project_'):
        return 'project'
    if nt.startswith('stage_') or nt == 'invoice_trigger':
        return 'stage'
    if nt in ('review_approved', 'review_revision') or nt.startswith('review_'):
        # review_pending_reminder points at a Task in NotificationService
        if nt == 'review_pending_reminder':
            return 'task'
        return 'review'
    if (
        nt.startswith('task_')
        or nt.startswith('adhoc_task_')
        or nt in ('new_comment', 'comment_mention', 'status_changed', 'on_hold_set', 'blocked_set')
    ):
        return 'task'
    return ''


def build_notification_link_path(notif):
    """Deep-link path for the frontend (detail page, not list)."""
    oid = getattr(notif, 'object_id', None)
    if not oid:
        return None
    entity = _canonical_entity_type(
        getattr(notif, 'object_type', None),
        getattr(notif, 'notif_type', None),
    )
    oid_str = str(oid)
    if entity == 'task':
        return f'/tasks/view/{oid_str}'
    if entity == 'subtask':
        return f'/subtasks/view/{oid_str}'
    if entity == 'project':
        return f'/projects/{oid_str}'
    if entity == 'followup':
        return f'/follow-ups?followUpId={oid_str}'
    if entity == 'review':
        return f'/reviews?reviewId={oid_str}'
    if entity == 'stage':
        try:
            from apps.projects.models import StageInstance
            project_id = (
                StageInstance.objects.filter(id=oid)
                .values_list('project_id', flat=True)
                .first()
            )
            if project_id:
                return f'/projects/{project_id}'
        except Exception:
            return None
    return None


class NotificationSerializer(serializers.ModelSerializer):
    link_path = serializers.SerializerMethodField()
    entity_type = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = (
            'id', 'company', 'recipient', 'notif_type', 'priority',
            'title', 'body', 'object_type', 'object_id',
            'is_read', 'read_at', 'email_sent',
            'link_path', 'entity_type',
            'created_at', 'updated_at',
        )
        read_only_fields = ('company', 'recipient')

        extra_kwargs = {
            'title': {'required': True, 'allow_blank': False}
        }

    def get_link_path(self, obj):
        return build_notification_link_path(obj)

    def get_entity_type(self, obj):
        return _canonical_entity_type(obj.object_type, obj.notif_type) or None

    def validate_title(self, value: str):
        if value is None:
            raise Exception("Title is required.")
        title = value.strip()
        if not title:
            raise Exception("Title cannot be empty or blank.")

        qs = Notification.objects.filter(title__iexact=title)
        if hasattr(Notification, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This title already exists.")
        return title
