from django.db import models
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager
from apps.tenancy.models import Company
from apps.projects.models import Project
from django.contrib.auth import get_user_model

User = get_user_model()


class Document(TimestampedModel):
    """
    Represents a logical document attached to a project or its sub-objects.
    Can have multiple versions.
    """
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='documents')
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='documents')
    name = models.CharField(max_length=255)
    
    # Generic relation to link to Task, Subtask, StageInstance, Review, Comment, etc.
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.UUIDField()
    content_object = GenericForeignKey('content_type', 'object_id')
    
    current_version = models.IntegerField(default=1)
    download_count = models.IntegerField(default=0)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='created_documents')

    objects = TenantScopedManager()

    class Meta:
        db_table = 'documents_document'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'project']),
            models.Index(fields=['content_type', 'object_id']),
        ]

    def __str__(self):
        return f"{self.name} (v{self.current_version})"


class DocumentVersion(TimestampedModel):
    """
    Represents a specific uploaded version of a Document.
    """
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name='versions')
    file = models.FileField(upload_to='documents/uploads/')
    version_number = models.IntegerField()
    upload_note = models.TextField(help_text="Mandatory note/comment for this version.")
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='uploaded_document_versions')

    class Meta:
        db_table = 'documents_document_version'
        ordering = ['-version_number']
        unique_together = ('document', 'version_number')

    def __str__(self):
        return f"{self.document.name} - v{self.version_number}"
