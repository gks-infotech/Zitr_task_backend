from rest_framework import serializers
from .models import AuditEntry


class AuditEntrySerializer(serializers.ModelSerializer):
    actor_name  = serializers.CharField(source='actor.full_name',  read_only=True)
    actor_email = serializers.CharField(source='actor.email',      read_only=True)
    visibility_display = serializers.CharField(source='get_visibility_display', read_only=True)

    class Meta:
        model  = AuditEntry
        fields = [
            # ── IDs ──────────────────────────────────────────────────────────
            'id',
            # ── Timestamp ────────────────────────────────────────────────────
            'created_at',
            # ── Actor ────────────────────────────────────────────────────────
            'actor', 'actor_name', 'actor_email',
            # ── Action ───────────────────────────────────────────────────────
            'action',
            # ── Object ───────────────────────────────────────────────────────
            'object_type', 'object_id', 'object_repr',
            # ── Parent project ───────────────────────────────────────────────
            'parent_project_id', 'parent_project_name',
            # ── Field-level diff ─────────────────────────────────────────────
            'field_changed', 'previous_value', 'new_value',
            # ── Legacy full-snapshot blobs ───────────────────────────────────
            'before_value', 'after_value',
            # ── Context ──────────────────────────────────────────────────────
            'change_reason', 'reschedule_count', 'revision_count',
            # ── IP (admin-only — filtered in view) ───────────────────────────
            'ip_address',
            # ── Visibility ───────────────────────────────────────────────────
            'visibility', 'visibility_display',
            # ── Extra ────────────────────────────────────────────────────────
            'metadata',
        ]
        read_only_fields = fields  # immutable — no writes via API
