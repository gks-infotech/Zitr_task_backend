import logging
# pyrefly: ignore [missing-import]
from rest_framework import generics, filters
from .models import AuditEntry
from .serializers import AuditEntrySerializer
from apps.tenancy.permissions import SameTenantPermission, CanViewAuditLog, ErpResourcePermission

logger = logging.getLogger(__name__)

class AuditEntryListAPIView(generics.ListAPIView):
    """
    Audit entries are immutable — only listing and retrieve allowed.

    Query params for filtering:
        object_type     — e.g. ProductType, WorkflowTemplate, Task, Project
        action          — e.g. created, updated, deleted, status_changed
        actor           — user ID (UUID)
        parent_project  — parent project ID
        visibility      — activity_feed | full_audit
        date_from       — ISO date, e.g. 2026-01-01
        date_to         — ISO date, e.g. 2026-12-31
        search          — text search across object_repr and actor name
    """
    serializer_class = AuditEntrySerializer
    permission_classes = [SameTenantPermission, CanViewAuditLog, ErpResourcePermission]
    erp_resource = 'activity_log'

    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields   = ['object_repr', 'actor__full_name', 'action', 'field_changed']
    ordering_fields = ['created_at', 'action', 'object_type']
    ordering        = ['-created_at']

    def get_queryset(self):
        user    = self.request.user
        company = getattr(user, 'company', None)
        if not company:
            return AuditEntry.objects.none()

        qs = AuditEntry.objects.filter(company=company).select_related('actor')

        from django.db.models import Q

        from apps.projects.selectors import (
            accessible_project_ids_for_user,
            user_has_company_wide_project_access,
        )
        from apps.tasks.models import Subtask, Task

        # Non-admins: only audit rows for accessible projects (and their tasks/subtasks/stages).
        if not user_has_company_wide_project_access(user):
            project_ids = [str(pid) for pid in accessible_project_ids_for_user(user)]
            task_ids = [str(tid) for tid in Task.objects.filter(project_id__in=project_ids).values_list('id', flat=True)]
            subtask_ids = [
                str(sid)
                for sid in Subtask.objects.filter(task__project_id__in=project_ids).values_list('id', flat=True)
            ]
            qs = qs.filter(
                Q(object_type='Project', object_id__in=project_ids)
                | Q(parent_project_id__in=project_ids)
                | Q(object_type='Task', object_id__in=task_ids)
                | Q(object_type='Subtask', object_id__in=subtask_ids)
            )

        # ── Filters ────────────────────────────────────────────────────────
        params = self.request.query_params

        object_type = params.get('object_type')
        if object_type:
            if object_type == 'Project':
                qs = qs.filter(Q(object_type='Project') | Q(object_type__in=['Task', 'Subtask', 'StageInstance'], parent_project_id__isnull=False))
            else:
                qs = qs.filter(object_type=object_type)

        action = params.get('action')
        if action:
            qs = qs.filter(action=action)

        actor = params.get('actor')
        if actor:
            qs = qs.filter(actor_id=actor)

        parent_project = params.get('parent_project')
        if parent_project:
            # Non-admins may only filter to projects they can access.
            from apps.projects.selectors import user_has_company_wide_project_access as _cw
            if not _cw(user) and str(parent_project) not in [str(pid) for pid in accessible_project_ids_for_user(user)]:
                return AuditEntry.objects.none()
            qs = qs.filter(parent_project_id=parent_project)

        visibility = params.get('visibility')
        if visibility:
            qs = qs.filter(visibility=visibility)

        date_from = params.get('date_from')
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)

        date_to = params.get('date_to')
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)

        # ── Filter by specific object (e.g. a single task) ─────────────────
        object_id = params.get('object_id')
        if object_id:
            qs = qs.filter(object_id=object_id)

        # ── IP address: only expose to admins ──────────────────────────────
        # Non-admin users get the queryset but ip_address is blanked in to_representation
        # (handled in serializer or here via annotation — we do it in get_serializer_context)
        return qs

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        user = self.request.user
        ctx['is_admin'] = getattr(user, 'role', None) in ('admin', 'platform_admin') or getattr(user, 'is_staff', False)
        return ctx

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        # Strip ip_address for non-admin users
        if not self.get_serializer_context().get('is_admin'):
            for entry in response.data.get('results', response.data):
                entry['ip_address'] = None
        return response

class AuditEntryDetailAPIView(generics.RetrieveAPIView):
    """
    Retrieve a single audit entry.
    """
    serializer_class = AuditEntrySerializer
    permission_classes = [SameTenantPermission, CanViewAuditLog, ErpResourcePermission]
    erp_resource = 'activity_log'
    
    def get_queryset(self):
        # Reuse list scoping so detail-by-ID cannot bypass membership.
        return AuditEntryListAPIView.get_queryset(self)
        
    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        user = self.request.user
        ctx['is_admin'] = getattr(user, 'role', None) in ('admin', 'platform_admin') or getattr(user, 'is_staff', False)
        return ctx

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        if not self.get_serializer_context().get('is_admin'):
            response.data['ip_address'] = None
        return response
