from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.contrib.contenttypes.models import ContentType
from .models import Document, DocumentVersion
from .serializers import DocumentListSerializer, DocumentSerializer
from apps.tenancy.mixins import BranchScopedMixin
from apps.tenancy.permissions import ErpResourcePermission
from apps.activity_log.models import AuditEntry
from django.db import transaction
from django.http import FileResponse
import mimetypes
import os
import uuid


class DocumentViewSet(BranchScopedMixin, viewsets.ModelViewSet):
    """
    ViewSet for managing project-level documents and their revisions.
    """
    serializer_class = DocumentSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'documents'

    branch_scope_strict = False  # Documents have no branch_id; allow null-branch rows

    def get_serializer_class(self):
        if self.action == 'list':
            return DocumentListSerializer
        return DocumentSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['include_versions'] = self.request.query_params.get('include_versions') == 'true'
        return ctx

    def get_queryset(self):
        user = self.request.user
        queryset = Document.objects.for_company(user.company).select_related(
            'created_by', 'project', 'content_type',
        ).prefetch_related('versions')

        # Non-admins: only documents on projects they own or belong to as team_members.
        from apps.projects.selectors import filter_queryset_by_project_access
        queryset = filter_queryset_by_project_access(queryset, user, project_lookup='project')

        project_id = self.request.query_params.get('project')
        object_type = self.request.query_params.get('object_type')
        object_id = self.request.query_params.get('object_id')

        if project_id:
            queryset = queryset.filter(project_id=project_id)
        if object_type and object_id:
            try:
                content_type = ContentType.objects.filter(model=object_type.lower()).first()
                if content_type:
                    queryset = queryset.filter(content_type=content_type, object_id=object_id)
            except Exception:
                pass

        return queryset

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        data = request.data
        project_id = data.get('project')
        file_obj = data.get('file')
        upload_note = data.get('upload_note')
        object_type_str = data.get('object_type') or 'project'
        object_id_str = data.get('object_id') or project_id
        name = data.get('name') or (file_obj.name if file_obj else 'Document')

        if not file_obj or not upload_note:
            return Response({'detail': 'Both file and upload_note are required.'}, status=status.HTTP_400_BAD_REQUEST)

        if not project_id:
            return Response({'detail': 'Project ID is required.'}, status=status.HTTP_400_BAD_REQUEST)

        from apps.projects.models import Project
        try:
            proj = Project.objects.get(id=project_id)
        except Project.DoesNotExist:
            return Response({'detail': 'Project not found.'}, status=status.HTTP_404_NOT_FOUND)

        from apps.projects.selectors import user_can_access_project
        if not user_can_access_project(request.user, proj):
            return Response({'detail': 'You do not have permission to upload documents to this project.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            content_type = ContentType.objects.filter(model=object_type_str.lower()).first()
            if not content_type:
                content_type = ContentType.objects.get(app_label='projects', model='project')
        except Exception:
            return Response({'detail': 'Invalid object_type.'}, status=status.HTTP_400_BAD_REQUEST)

        doc = Document.objects.create(
            company=request.user.company,
            project=proj,
            name=name,
            content_type=content_type,
            object_id=object_id_str,
            created_by=request.user
        )

        DocumentVersion.objects.create(
            document=doc,
            file=file_obj,
            version_number=1,
            upload_note=upload_note,
            uploaded_by=request.user
        )

        # Log to activity
        AuditEntry.objects.create(
            company=request.user.company,
            actor=request.user,
            action='created',
            object_type='Document',
            object_id=str(doc.id),
            object_repr=doc.name,
            parent_project_id=str(proj.id),
            parent_project_name=proj.name,
            after_value={'name': doc.name, 'version': 1, 'attached_to': object_type_str}
        )

        serializer = self.get_serializer(doc)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='upload-revision')
    @transaction.atomic
    def upload_revision(self, request, pk=None):
        doc = self.get_object()
        file_obj = request.data.get('file')
        upload_note = request.data.get('upload_note')
        new_name = request.data.get('name', '').strip()

        if not file_obj or not upload_note:
            return Response({'detail': 'Both file and upload_note are required.'}, status=status.HTTP_400_BAD_REQUEST)

        new_version_num = doc.current_version + 1

        DocumentVersion.objects.create(
            document=doc,
            file=file_obj,
            version_number=new_version_num,
            upload_note=upload_note,
            uploaded_by=request.user
        )

        update_fields = ['current_version']
        doc.current_version = new_version_num
        if new_name and new_name != doc.name:
            doc.name = new_name
            update_fields.append('name')
        doc.save(update_fields=update_fields)

        # Log to activity
        AuditEntry.objects.create(
            company=request.user.company,
            actor=request.user,
            action='updated',
            object_type='Document',
            object_id=str(doc.id),
            object_repr=doc.name,
            parent_project_id=str(doc.project_id) if doc.project_id else None,
            parent_project_name=doc.project.name if getattr(doc, 'project', None) else None,
            after_value={'name': doc.name, 'version': new_version_num}
        )

        serializer = self.get_serializer(doc)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        doc = self.get_object()
        user = request.user

        # Only admin/manager can delete documents
        if getattr(user, 'role', 'employee') not in ['admin', 'ceo', 'manager', 'platform_admin']:
            return Response(
                {'detail': 'You do not have permission to delete documents.'},
                status=status.HTTP_403_FORBIDDEN
            )

        doc_name = doc.name
        doc_id = str(doc.id)
        project_id = str(doc.project_id) if doc.project_id else None
        project_name = doc.project.name if getattr(doc, 'project', None) else None

        doc.delete()

        # Log to activity
        try:
            AuditEntry.objects.create(
                company=user.company,
                actor=user,
                action='deleted',
                object_type='Document',
                object_id=doc_id,
                object_repr=doc_name,
                parent_project_id=project_id,
                parent_project_name=project_name,
                after_value={'name': doc_name}
            )
        except Exception:
            pass  # Never let audit log failure block the delete

        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['get'], url_path='file')
    def file(self, request, pk=None):
        """Stream a document version's bytes (latest unless ?version=N).

        Served through the API so preview/download don't depend on how /media/ is
        exposed in each environment. ?disposition=inline renders in the browser.
        """
        doc = self.get_object()
        versions = doc.versions.all()
        version_param = request.query_params.get('version')
        if version_param:
            version = versions.filter(version_number=version_param).first()
        else:
            version = versions.order_by('-version_number').first()
        if not version or not version.file:
            return Response({'detail': 'No file is attached to this document.'}, status=status.HTTP_404_NOT_FOUND)

        try:
            file_handle = version.file.open('rb')
        except (FileNotFoundError, OSError):
            return Response({'detail': 'The file could not be found on the server.'}, status=status.HTTP_404_NOT_FOUND)

        filename = os.path.basename(version.file.name)
        content_type = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
        response = FileResponse(
            file_handle,
            as_attachment=request.query_params.get('disposition') != 'inline',
            filename=filename,
            content_type=content_type,
        )
        response['Access-Control-Expose-Headers'] = 'Content-Disposition, Content-Type'
        return response

    SHEET_PREVIEW_MAX_ROWS = 500
    SHEET_PREVIEW_MAX_SHEETS = 10

    @action(detail=True, methods=['get'], url_path='preview')
    def preview(self, request, pk=None):
        """Render spreadsheet versions (xlsx/xlsm/csv) as HTML tables for in-app preview."""
        doc = self.get_object()
        versions = doc.versions.all()
        version_param = request.query_params.get('version')
        version = (versions.filter(version_number=version_param).first() if version_param
                   else versions.order_by('-version_number').first())
        if not version or not version.file:
            return Response({'detail': 'No file is attached to this document.'}, status=status.HTTP_404_NOT_FOUND)

        ext = os.path.splitext(version.file.name)[1].lower()
        if ext not in ('.xlsx', '.xlsm', '.csv'):
            return Response({'detail': 'Preview is not supported for this file type.'}, status=status.HTTP_400_BAD_REQUEST)

        import pandas as pd
        try:
            with version.file.open('rb') as fh:
                if ext == '.csv':
                    sheets = {'Sheet1': pd.read_csv(fh, nrows=self.SHEET_PREVIEW_MAX_ROWS, dtype=str, keep_default_na=False)}
                else:
                    sheets = pd.read_excel(fh, sheet_name=None, nrows=self.SHEET_PREVIEW_MAX_ROWS, dtype=str,
                                           keep_default_na=False, engine='openpyxl')
        except (FileNotFoundError, OSError):
            return Response({'detail': 'The file could not be found on the server.'}, status=status.HTTP_404_NOT_FOUND)
        except Exception:
            return Response({'detail': 'This spreadsheet could not be read for preview.'}, status=status.HTTP_422_UNPROCESSABLE_ENTITY)

        result = []
        for name, frame in list(sheets.items())[:self.SHEET_PREVIEW_MAX_SHEETS]:
            result.append({
                'name': str(name),
                'html': frame.to_html(index=False, border=0, escape=True, na_rep=''),
                'truncated': len(frame) >= self.SHEET_PREVIEW_MAX_ROWS,
            })
        return Response({'sheets': result}, status=status.HTTP_200_OK)

    @action(detail=True, methods=['post'], url_path='download')
    def record_download(self, request, pk=None):
        doc = self.get_object()
        doc.download_count += 1
        doc.save(update_fields=['download_count'])
        return Response({'detail': 'Download recorded.', 'download_count': doc.download_count}, status=status.HTTP_200_OK)
