from rest_framework import serializers
from .models import Comment


def _role_label(user):
    if not user:
        return None
    return user.role_name or user.get_role_display()


class NestedCommentSerializer(serializers.ModelSerializer):
    """
    A recursive serializer that serializes a comment and its replies.
    """
    author_name = serializers.CharField(source='author.full_name', read_only=True)
    author_initials = serializers.CharField(source='author.initials', read_only=True)
    author_avatar = serializers.URLField(source='author.avatar', read_only=True, allow_null=True)
    author_role = serializers.CharField(source='author.role', read_only=True)
    author_role_label = serializers.SerializerMethodField()
    author_designation = serializers.SerializerMethodField()
    replies = serializers.SerializerMethodField()
    linked_object_type = serializers.SerializerMethodField()
    linked_object_name = serializers.SerializerMethodField()
    linked_object_code = serializers.SerializerMethodField()
    project_name = serializers.CharField(source='project.name', read_only=True)
    task_title = serializers.CharField(source='task.title', read_only=True, allow_null=True)
    task_code = serializers.CharField(source='task.task_code', read_only=True, allow_null=True)
    task_status = serializers.CharField(source='task.status', read_only=True, allow_null=True)
    task_assignee = serializers.UUIDField(source='task.assignee_id', read_only=True, allow_null=True)
    task_assignee_name = serializers.SerializerMethodField()
    task_assignee_role_label = serializers.SerializerMethodField()
    comment_type_label = serializers.CharField(source='get_comment_type_display', read_only=True)
    purpose_label = serializers.CharField(source='get_purpose_display', read_only=True)

    class Meta:
        model = Comment
        fields = [
            'id', 'author', 'author_name', 'author_initials', 'author_avatar',
            'author_role', 'author_role_label', 'author_designation',
            'content_type', 'object_id', 'linked_object_type', 'linked_object_name', 'linked_object_code',
            'parent', 'project', 'project_name',
            'task', 'task_title', 'task_code', 'task_status',
            'task_assignee', 'task_assignee_name', 'task_assignee_role_label',
            'comment_type', 'comment_type_label', 'purpose', 'purpose_label',
            'body', 'mentions', 'is_edited', 'edited_at', 'is_deleted',
            'created_at', 'updated_at', 'replies'
        ]
        extra_kwargs = {
            'content_type': {'read_only': True},  # resolved in perform_create from string model name
            'object_id': {'required': False},       # passed explicitly in perform_create kwargs
            'comment_type': {'required': False},
            'purpose': {'required': False},
        }
        read_only_fields = ('company', 'author', 'is_edited', 'edited_at', 'is_deleted', 'project', 'task')

    def get_replies(self, obj):
        # Recursively serialize replies
        # We only do this if it's not deleted? Actually, deleted parents can still show replies.
        replies = obj.replies.filter(company_id=obj.company_id, author__company_id=obj.company_id)
        return NestedCommentSerializer(replies, many=True, context=self.context).data

    def get_author_role_label(self, obj):
        return _role_label(obj.author)

    def get_author_designation(self, obj):
        designation = getattr(obj.author, 'designation', None)
        return getattr(designation, 'name', None) if designation else None

    def get_task_assignee_name(self, obj):
        assignee = getattr(obj.task, 'assignee', None) if obj.task_id else None
        return assignee.full_name if assignee else None

    def get_task_assignee_role_label(self, obj):
        assignee = getattr(obj.task, 'assignee', None) if obj.task_id else None
        return _role_label(assignee)

    def get_linked_object_type(self, obj):
        return obj.content_type.model

    def get_linked_object_name(self, obj):
        if not obj.content_object:
            return None
        # Try a few common attributes for name/title
        for attr in ['title', 'name', 'code']:
            if hasattr(obj.content_object, attr):
                return getattr(obj.content_object, attr)
        return str(obj.content_object)

    def get_linked_object_code(self, obj):
        target = obj.content_object
        if not target:
            return None
        for attr in ('task_code', 'subtask_code', 'follow_up_code', 'code'):
            value = getattr(target, attr, None)
            if value:
                return value
        return None


class CommentSerializer(NestedCommentSerializer):
    """
    Main serializer, exactly the same as Nested but used as entry point.
    """
    pass


class CommentListSerializer(NestedCommentSerializer):
    """Flat comment LIST for CommentsPage — no recursive replies by default."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_replies'):
            self.fields.pop('replies', None)
