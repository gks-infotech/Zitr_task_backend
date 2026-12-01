import os

from rest_framework import serializers
from .models import Document, DocumentVersion
from django.contrib.contenttypes.models import ContentType

class DocumentVersionSerializer(serializers.ModelSerializer):
    uploaded_by_name = serializers.CharField(source='uploaded_by.full_name', read_only=True)
    uploaded_at = serializers.DateTimeField(source='created_at', read_only=True)
    file_name = serializers.SerializerMethodField()
    file_size = serializers.SerializerMethodField()
    file_available = serializers.SerializerMethodField()
    
    class Meta:
        model = DocumentVersion
        fields = ['id', 'file', 'file_name', 'file_size', 'file_available', 'version_number', 'upload_note', 'uploaded_by', 'uploaded_by_name', 'created_at', 'uploaded_at']
        read_only_fields = ['id', 'version_number', 'uploaded_by', 'created_at', 'uploaded_at']

    def get_file_name(self, obj):
        return os.path.basename(obj.file.name) if obj.file else None

    def get_file_size(self, obj):
        try:
            return obj.file.size if obj.file else None
        except (FileNotFoundError, OSError):
            return None

    def get_file_available(self, obj):
        try:
            return bool(obj.file) and obj.file.storage.exists(obj.file.name)
        except Exception:
            return False

class DocumentSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    project_name = serializers.CharField(source='project.name', read_only=True, default=None)
    versions = DocumentVersionSerializer(many=True, read_only=True)
    latest_version = serializers.SerializerMethodField()
    linked_object_type = serializers.SerializerMethodField()
    
    class Meta:
        model = Document
        fields = [
            'id', 'project', 'project_name', 'name', 'content_type', 'object_id', 
            'current_version', 'download_count', 'created_by', 
            'created_by_name', 'created_at', 'versions', 'latest_version',
            'linked_object_type'
        ]
        read_only_fields = ['id', 'current_version', 'download_count', 'created_by', 'created_at']

    def get_latest_version(self, obj):
        # Prefer prefetched versions to avoid N+1 on list
        versions = list(obj.versions.all())
        if versions:
            version = max(versions, key=lambda v: v.version_number or 0)
            return DocumentVersionSerializer(version, context=self.context).data
        return None
        
    def get_linked_object_type(self, obj):
        if obj.content_type:
            return obj.content_type.model
        return None


class DocumentListSerializer(DocumentSerializer):
    """Lean document LIST: no nested versions[]; keep latest_version summary only."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.context.get('include_versions'):
            self.fields.pop('versions', None)
