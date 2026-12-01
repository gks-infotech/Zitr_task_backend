from rest_framework import serializers
from .models import TimeLog

class TimeLogSerializer(serializers.ModelSerializer):
    user_name = serializers.CharField(source='user.full_name', read_only=True)
    project_name = serializers.SerializerMethodField()
    project_code = serializers.SerializerMethodField()
    linked_object_type = serializers.SerializerMethodField()
    linked_object_name = serializers.SerializerMethodField()
    is_billable = serializers.SerializerMethodField()

    class Meta:
        model = TimeLog
        fields = (
            'id', 'company', 'user', 'user_name', 'branch',
            'content_type', 'object_id',
            'project', 'project_name', 'project_code', 'stage',
            'hours_spent', 'date_of_work', 'category', 'notes',
            'task_status_at_log', 'completion_percentage_at_log', 'round_number',
            'linked_object_type', 'linked_object_name', 'is_billable',
            'created_at', 'updated_at',
        )
        read_only_fields = ('company', 'user', 'user_name', 'project_name', 'project_code')

    def get_project_name(self, obj):
        return obj.project.name if obj.project_id else None

    def get_project_code(self, obj):
        return obj.project.code if obj.project_id else None

    def get_linked_object_type(self, obj):
        if not obj.content_type:
            return None
        return obj.content_type.model.title()

    def get_linked_object_name(self, obj):
        if not obj.content_object:
            return str(obj.object_id)
        return getattr(obj.content_object, 'title', str(obj.content_object))

    def get_is_billable(self, obj):
        if obj.project and hasattr(obj.project, 'product_type') and obj.project.product_type:
            return obj.project.product_type.is_billable
        return False


class TimeLogListSerializer(TimeLogSerializer):
    """Explicit list serializer (same fields; used so list views avoid fields=__all__)."""

    class Meta(TimeLogSerializer.Meta):
        read_only_fields = TimeLogSerializer.Meta.read_only_fields
