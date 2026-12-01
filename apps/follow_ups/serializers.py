"""
FollowUp serializers — full BRD v4.1 implementation.
"""
import re

from rest_framework import serializers
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from .models import FollowUp, FollowUpStatus
from apps.comments.models import Comment
from apps.product_types.models import ProductFollowUpType
from apps.tasks.serializers import RecurrenceRuleSerializer


def _plain_text(value):
    if not value:
        return ''
    text = re.sub(r'<[^>]+>', ' ', str(value))
    return re.sub(r'\s+', ' ', text).strip()


class FollowUpSerializer(serializers.ModelSerializer):
    # Read-only computed/nested
    assignee_name = serializers.SerializerMethodField()
    assignee_initials = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    last_modified_by_name = serializers.SerializerMethodField()
    completed_by_name = serializers.SerializerMethodField()
    is_overdue = serializers.SerializerMethodField()
    content_type_model = serializers.SerializerMethodField()
    linked_object_repr = serializers.SerializerMethodField()
    follow_up_type_id = serializers.PrimaryKeyRelatedField(
        source='follow_up_type',
        queryset=ProductFollowUpType.objects.all(),
        required=False,
        allow_null=True,
    )
    follow_up_type_name = serializers.SerializerMethodField()
    follow_up_type_icon_url = serializers.SerializerMethodField()
    linked_to_label = serializers.SerializerMethodField()
    latest_remark = serializers.SerializerMethodField()
    recurrence_rule = RecurrenceRuleSerializer(required=False, allow_null=True)

    class Meta:
        model = FollowUp
        fields = [
            'id', 'follow_up_code',
            # Core
            'title', 'description',
            'follow_up_type_id', 'follow_up_type_name', 'follow_up_type_icon_url',
            # Link
            'linked_object_type', 'content_type', 'object_id',
            'content_type_model', 'linked_object_repr', 'linked_to_label',
            # Assignment
            'assignee', 'assignee_name', 'assignee_initials',
            'created_by', 'created_by_name',
            'last_modified_by', 'last_modified_by_name',
            # Scheduling
            'priority', 'due_date', 'due_time', 'reminder',
            # Status
            'status', 'overdue_flag', 'is_overdue',
            # Progress
            'completion_percentage', 'total_actual_hours',
            # Reschedule
            'reschedule_count', 'rescheduled_date', 'reschedule_comment', 'reschedule_history',
            # Completion
            'completion_notes', 'completed_by', 'completed_by_name', 'completed_date',
            # Cancellation
            'cancellation_reason',
            # Remarks
            'latest_remark',
            # Recurrence
            'is_recurring', 'recurrence_rule',
            'parent_series_id', 'occurrence_number', 'occurrence_total',
            # Flags
            'is_auto_triggered',
            # Timestamps
            'created_at', 'updated_at',
        ]
        read_only_fields = (
            'id', 'company',
            'created_by', 'last_modified_by',
            'completed_by', 'completed_date',
            'reschedule_count', 'reschedule_history',
            'parent_series_id', 'occurrence_number', 'occurrence_total',
            'overdue_flag', 'is_auto_triggered',
            'follow_up_type_name', 'follow_up_type_icon_url',
            'linked_to_label', 'latest_remark',
            'created_at', 'updated_at',
        )

    def validate_follow_up_code(self, value):
        """Accept client-provided codes; strip spaces and enforce uniqueness per company."""
        code = re.sub(r'\s+', '', (value or '').strip().upper())
        if not code:
            return ''
        if len(code) > 30:
            raise serializers.ValidationError('Follow-up code must be 30 characters or fewer.')
        request = self.context.get('request')
        company = getattr(getattr(request, 'user', None), 'company', None)
        if company:
            qs = FollowUp.objects.filter(company=company, follow_up_code__iexact=code)
            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise serializers.ValidationError('A follow-up with this code already exists.')
        return code

    def validate_follow_up_type_id(self, value):
        if value is None:
            return value
        request = self.context.get('request')
        company = getattr(getattr(request, 'user', None), 'company', None)
        if company and value.company_id != company.id:
            raise serializers.ValidationError('Invalid follow-up type for this organization.')
        if not value.is_active:
            raise serializers.ValidationError('This follow-up type is inactive.')
        return value

    # ── Computed field methods ────────────────────────────────────────────────

    def get_assignee_name(self, obj):
        return obj.assignee.full_name if obj.assignee_id else None

    def get_assignee_initials(self, obj):
        return obj.assignee.initials if obj.assignee_id else None

    def get_created_by_name(self, obj):
        return obj.created_by.full_name if obj.created_by_id else None

    def get_last_modified_by_name(self, obj):
        return obj.last_modified_by.full_name if obj.last_modified_by_id else None

    def get_completed_by_name(self, obj):
        return obj.completed_by.full_name if obj.completed_by_id else None

    def get_is_overdue(self, obj):
        if obj.status in (FollowUpStatus.COMPLETED, FollowUpStatus.CANCELLED):
            return False
        return obj.due_date < timezone.now().date()

    def get_content_type_model(self, obj):
        return obj.content_type.model if obj.content_type_id else None

    def get_linked_object_repr(self, obj):
        if obj.content_object:
            return str(obj.content_object)
        return None

    def get_linked_to_label(self, obj):
        linked_type = (obj.linked_object_type or 'none').strip().lower()
        if linked_type in ('', 'none'):
            return None
        type_label = linked_type.replace('_', ' ').title()
        name = self.get_linked_object_repr(obj)
        if name:
            return f'{type_label} - {name}'
        return type_label

    def get_latest_remark(self, obj):
        annotated = getattr(obj, '_latest_remark', None)
        if annotated is not None:
            return _plain_text(annotated) or None
        try:
            fu_ct = ContentType.objects.get_for_model(FollowUp)
            body = (
                Comment.objects.filter(
                    content_type=fu_ct,
                    object_id=obj.pk,
                    is_deleted=False,
                )
                .order_by('-created_at')
                .values_list('body', flat=True)
                .first()
            )
            return _plain_text(body) or None
        except Exception:
            return None

    def get_follow_up_type_name(self, obj):
        return obj.follow_up_type.name if obj.follow_up_type_id else None

    def get_follow_up_type_icon_url(self, obj):
        icon = getattr(obj.follow_up_type, 'icon', None) if obj.follow_up_type_id else None
        if not icon:
            return None
        request = self.context.get('request')
        url = icon.url
        if request is not None:
            return request.build_absolute_uri(url)
        return url

    # ── Validation ────────────────────────────────────────────────────────────

    def validate(self, data):
        # If linked_object_type is not 'none', object_id must be provided
        linked_type = data.get('linked_object_type', getattr(self.instance, 'linked_object_type', 'none'))
        object_id = data.get('object_id', getattr(self.instance, 'object_id', None))
        if linked_type != 'none' and not object_id:
            raise serializers.ValidationError({
                'object_id': 'A linked object ID is required when Linked Object Type is not Standalone.'
            })

        # Rescheduled status requires rescheduled_date and reschedule_comment
        new_status = data.get('status', getattr(self.instance, 'status', None))
        if new_status == FollowUpStatus.RESCHEDULED:
            if not data.get('rescheduled_date') and not getattr(self.instance, 'rescheduled_date', None):
                raise serializers.ValidationError({
                    'rescheduled_date': 'Rescheduled date is required when status is Rescheduled.'
                })
            if not data.get('reschedule_comment') and not getattr(self.instance, 'reschedule_comment', ''):
                raise serializers.ValidationError({
                    'reschedule_comment': 'Reschedule comment is required when status is Rescheduled.'
                })

        # Cancelled requires cancellation_reason
        if new_status == FollowUpStatus.CANCELLED:
            if not data.get('cancellation_reason') and not getattr(self.instance, 'cancellation_reason', ''):
                raise serializers.ValidationError({
                    'cancellation_reason': 'Cancellation reason is required when cancelling a follow-up.'
                })

        return data

    # ── Create / Update ───────────────────────────────────────────────────────

    def _resolve_content_type(self, linked_object_type, object_id):
        """Resolve content_type FK from the linked_object_type string."""
        from django.contrib.contenttypes.models import ContentType
        MODEL_MAP = {
            'project': ('projects', 'project'),
            'stage':   ('projects', 'stageinstance'),
            'task':    ('tasks', 'task'),
            'subtask': ('tasks', 'subtask'),
            'review':  ('reviews', 'review'),
        }
        if linked_object_type == 'none' or not object_id:
            return None
        app_label, model_name = MODEL_MAP.get(linked_object_type, (None, None))
        if not app_label:
            return None
        try:
            return ContentType.objects.get(app_label=app_label, model=model_name)
        except ContentType.DoesNotExist:
            return None

    def create(self, validated_data):
        from apps.tasks.models import RecurrenceRule
        from apps.follow_ups.services import initialise_follow_up_series, generate_all_follow_up_occurrences
        recurrence_data = validated_data.pop('recurrence_rule', None)
        
        linked_type = validated_data.get('linked_object_type', 'none')
        object_id = validated_data.get('object_id')
        validated_data['content_type'] = self._resolve_content_type(linked_type, object_id)
        if linked_type == 'none':
            validated_data['object_id'] = None
            
        follow_up = super().create(validated_data)
        
        # Handle recurrence
        if recurrence_data and follow_up.is_recurring:
            rule = RecurrenceRule.objects.create(**recurrence_data)
            follow_up.recurrence_rule = rule
            follow_up.save(update_fields=['recurrence_rule'])
            # Initialise series: sets parent_series_id + occurrence_number=1
            initialise_follow_up_series(follow_up)
            # Pre-generate ALL future occurrences immediately so the feature works
            # without Celery being active (critical for dev environments)
            generate_all_follow_up_occurrences(follow_up)
            
        return follow_up

    def update(self, instance, validated_data):
        from apps.tasks.models import RecurrenceRule
        from apps.follow_ups.services import initialise_follow_up_series, generate_all_follow_up_occurrences
        from apps.follow_ups.models import FollowUp
        recurrence_data = validated_data.pop('recurrence_rule', None)
        
        linked_type = validated_data.get('linked_object_type', instance.linked_object_type)
        object_id = validated_data.get('object_id', instance.object_id)
        validated_data['content_type'] = self._resolve_content_type(linked_type, object_id)
        if linked_type == 'none':
            validated_data['object_id'] = None
            
        instance = super().update(instance, validated_data)
        
        # Handle recurrence update
        if recurrence_data is not None and instance.is_recurring:
            rule_changed = False
            if instance.recurrence_rule:
                for attr, value in recurrence_data.items():
                    if getattr(instance.recurrence_rule, attr) != value:
                        rule_changed = True
                    setattr(instance.recurrence_rule, attr, value)
                instance.recurrence_rule.save()
            else:
                rule = RecurrenceRule.objects.create(**recurrence_data)
                instance.recurrence_rule = rule
                instance.save(update_fields=['recurrence_rule'])
                rule_changed = True

            # Initialise series if not already done
            if not instance.parent_series_id:
                initialise_follow_up_series(instance)
                rule_changed = True

            # If rule changed, delete old future occurrences and regenerate them
            if rule_changed and instance.parent_series_id:
                # Remove pending future occurrences only (keep completed/cancelled)
                FollowUp.objects.filter(
                    parent_series_id=instance.parent_series_id,
                    status='pending',
                    occurrence_number__gt=instance.occurrence_number or 1,
                ).delete()
                generate_all_follow_up_occurrences(instance)

        elif not instance.is_recurring and instance.recurrence_rule:
            instance.recurrence_rule.delete()
            instance.recurrence_rule = None
            instance.save(update_fields=['recurrence_rule'])
            
        return instance

        extra_kwargs = {
            'title': {'required': True, 'allow_blank': False}
        }

    def validate_title(self, value: str):
        if value is None:
            raise serializers.ValidationError("Title is required.")
        title = value.strip()
        if not title:
            raise serializers.ValidationError("Title cannot be empty or blank.")
        return title


class FollowUpOptionSerializer(serializers.ModelSerializer):
    """Minimal follow-up row for dropdowns / filter facets."""
    assignee_name = serializers.SerializerMethodField()

    class Meta:
        model = FollowUp
        fields = (
            'id', 'follow_up_code', 'title', 'status', 'priority',
            'assignee', 'assignee_name', 'due_date',
        )
        read_only_fields = fields

    def get_assignee_name(self, obj):
        return obj.assignee.full_name if obj.assignee_id else None


class FollowUpListSerializer(FollowUpSerializer):
    """Lean follow-up LIST: omit recurrence_rule / reschedule_history unless opted in."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_recurrence'):
            self.fields.pop('recurrence_rule', None)
        if not self.context.get('include_history'):
            self.fields.pop('reschedule_history', None)
