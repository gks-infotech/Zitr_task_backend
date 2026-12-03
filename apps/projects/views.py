"""
Project views — full CRUD + archive/reopen + team management + activity history + search/filter
"""
import logging
import math
from datetime import timedelta
from http.client import responses as HTTP_STATUS_CODES

import pandas as pd
from django.db import transaction
from django.db.models import Case, CharField, Count, ExpressionWrapper, F, FloatField, Prefetch, Q, Value, When
from django.utils import timezone

from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from zitrflow_backend.validators import validate_unique_name_ignore_space_case
from zitrflow_backend.progress_filter import apply_progress_filter
from zitrflow_backend.csv_params import apply_id_in_filter, apply_text_multi_filter

from apps.activity_log.models import AuditEntry
from apps.notifications.models import Notification, NotificationType
from apps.product_types.models import PredefinedTask, ProductType, StageDefinition, WorkflowTemplate
from apps.tasks.models import Subtask, Task, TaskStatus
from apps.tenancy.branch_scope import (
    apply_branch_scope,
    assert_object_branch_allowed,
    default_branch_for_create,
    require_branch_for_create,
)
from apps.tenancy.mixins import BranchScopedMixin
from apps.tenancy.permissions import ErpResourcePermission, IsCompanyAdmin, SameTenantPermission
from apps.users.models import Role, User

from .models import ALLOWED_STATUS_TRANSITIONS, Project, StageInstance
from .selectors import (
    filter_active_projects,
    scope_projects_to_user,
    scope_stage_instances_to_user,
    user_can_manage_project,
)
from .serializers import (
    ProjectListSerializer,
    ProjectOptionSerializer,
    ProjectSerializer,
    StageInstanceListSerializer,
    StageInstanceOptionSerializer,
    StageInstanceSerializer,
    TeamMemberSerializer,
)


class ScopedProjectQuerysetMixin:
    """Apply company + membership/assignment visibility to Project get_object / get_queryset."""

    def get_queryset(self):
        user = self.request.user
        if not user.is_authenticated or not user.company:
            return Project.objects.none()
        qs = Project.objects.filter(company=user.company).prefetch_related('tasks')
        return scope_projects_to_user(qs, user)

    def assert_can_manage_project(self, project):
        """Block project mutations for assignee-only (implied) access."""
        if not user_can_manage_project(self.request.user, project):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied(
                'You have view-only access to this project via task assignment.'
            )


class ScopedStageInstanceQuerysetMixin:
    """Apply company + parent-project membership visibility to StageInstance."""

    def get_queryset(self):
        user = self.request.user
        if not user.is_authenticated or not user.company:
            return StageInstance.objects.none()
        qs = StageInstance.objects.filter(company=user.company).select_related('project', 'owner')
        return scope_stage_instances_to_user(qs, user)

logger = logging.getLogger(__name__)

def _is_manager_or_admin(user):
    from apps.users.models import MANAGER_LIKE_ROLES
    return user.role in MANAGER_LIKE_ROLES

def _project_list_base_queryset(
    request,
    *,
    annotate_task_counts=True,
    include_team=False,
    prefetch_stages=True,
    select_related_full=True,
):
    """
    Shared filtered project queryset for list + options.
    Annotates task counts in SQL; prefetches flat stages for stage-name helpers.
    Does not prefetch the full task graph.
    """
    user = request.user
    if not user.is_authenticated or not user.company:
        return Project.objects.none()

    today = timezone.localdate()
    terminal_statuses = [TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.ARCHIVED]

    qs = Project.objects.filter(company=user.company)
    if select_related_full:
        qs = qs.select_related(
            'product_type',
            'workflow_template',
            'owner',
            'department',
            'branch',
            'created_by',
        )
    if prefetch_stages:
        qs = qs.prefetch_related(
            Prefetch(
                'stage_instances',
                queryset=StageInstance.objects.select_related('owner').order_by('order', 'id'),
            ),
        )
    if include_team:
        qs = qs.prefetch_related(
            'team_members',
            'team_members__department',
            'team_members__designation',
            'stage_instances__owner__department',
            'stage_instances__owner__designation',
        )

    if annotate_task_counts:
        qs = qs.annotate(
            annotated_total_tasks=Count('tasks', distinct=True),
            annotated_completed_tasks=Count(
                'tasks',
                filter=Q(tasks__status=TaskStatus.COMPLETED),
                distinct=True,
            ),
            annotated_overdue_tasks=Count(
                'tasks',
                filter=(
                    Q(tasks__due_date__lt=today)
                    & ~Q(tasks__status__in=terminal_statuses)
                ),
                distinct=True,
            ),
        )

    qs = scope_projects_to_user(qs, user)
    search = request.query_params.get('search', '').strip()
    if search:
        qs = qs.filter(
            Q(name__icontains=search) |
            Q(code__icontains=search) |
            Q(client_name__icontains=search) |
            Q(product_type__name__icontains=search) |
            Q(owner__full_name__icontains=search) |
            Q(priority__icontains=search) |
            Q(status__icontains=search)
        )
    status_filter = request.query_params.get('status')
    if status_filter:
        if ',' in status_filter:
            qs = qs.filter(status__in=status_filter.split(','))
        else:
            qs = qs.filter(status=status_filter)
    elif request.query_params.get('active_only') == 'true':
        qs = filter_active_projects(qs)
    elif request.method == 'GET' and request.query_params.get('include_archived') != 'true':
        qs = qs.exclude(status='archived')

    code = request.query_params.get('code')
    if code:
        qs = apply_text_multi_filter(qs, 'code', code)

    name = request.query_params.get('name')
    if name:
        qs = apply_text_multi_filter(qs, 'name', name)

    client_name = request.query_params.get('client_name')
    if client_name:
        qs = apply_text_multi_filter(qs, 'client_name', client_name)

    priority = request.query_params.get('priority')
    if priority:
        qs = qs.filter(priority__in=priority.split(','))

    qs = apply_progress_filter(qs, request.query_params)

    qs = apply_id_in_filter(qs, 'owner_id', request.query_params.get('owner'))
    qs = apply_id_in_filter(qs, 'product_type_id', request.query_params.get('product_type'))
    start_after = request.query_params.get('start_after')
    if start_after:
        qs = qs.filter(planned_start_date__gte=start_after)
    end_before = request.query_params.get('end_before')
    if end_before:
        qs = qs.filter(planned_end_date__lte=end_before)
    is_at_risk = request.query_params.get('is_at_risk')
    if is_at_risk == 'true':
        prefs = user.company.preferences.get('project_defaults', {})
        risk_delay_percentage = float(prefs.get('risk_delay_percentage', 50))
        risk_overdue_days = int(prefs.get('risk_overdue_days', 2))
        risk_terminal = [TaskStatus.COMPLETED, TaskStatus.CANCELLED]
        qs = qs.annotate(
            task_count=Count('tasks', distinct=True),
            delayed_task_count=Count(
                'tasks',
                filter=Q(tasks__due_date__lt=today) & ~Q(tasks__status__in=risk_terminal),
                distinct=True,
            ),
            severely_overdue_task_count=Count(
                'tasks',
                filter=Q(tasks__due_date__lte=today - timedelta(days=risk_overdue_days))
                & ~Q(tasks__status__in=risk_terminal),
                distinct=True,
            ),
        ).annotate(
            delay_threshold=ExpressionWrapper(
                F('task_count') * (risk_delay_percentage / 100.0),
                output_field=FloatField(),
            )
        ).filter(
            Q(severely_overdue_task_count__gt=0)
            | Q(task_count__gt=0, delayed_task_count__gte=F('delay_threshold'))
        ).exclude(status__in=['completed', 'cancelled', 'archived'])

    # Do not apply org-unit filtering here.
    # Admins already get company-wide access via scope_projects_to_user;
    # everyone else is limited to ownership / team / task assignment.
    # Branch switching must not hide assigned CRM projects (notification deep-links).

    ordering = request.query_params.get('ordering')
    if ordering:
        qs = qs.order_by(ordering)
    else:
        qs = qs.order_by('-created_at')

    return qs


class ProjectListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = ProjectSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    # Transactional projects: keep legacy/CRM null-branch rows visible in-scope.
    branch_scope_strict = False
    def get_permissions(self):
        if self.request.method == 'GET':
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_serializer_class(self):
        # GET list → slim payload; POST create still uses full ProjectSerializer
        if self.request.method == 'GET':
            return ProjectListSerializer
        return ProjectSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        params = self.request.query_params
        ctx['include_stages'] = params.get('include_stages') == 'true'
        ctx['include_team'] = params.get('include_team') == 'true'
        return ctx

    def get_queryset(self):
        include_team = self.request.query_params.get('include_team') == 'true'
        return _project_list_base_queryset(
            self.request,
            annotate_task_counts=True,
            include_team=include_team,
        )

    def perform_create(self, serializer):
        try:
            user = self.request.user
            save_kwargs = {
                'company': user.company,
                'created_by': user,
                'status': serializer.validated_data.get('status', 'active'),
            }
            if not serializer.validated_data.get('branch'):
                branch = require_branch_for_create(self.request)
                if branch is not None:
                    save_kwargs['branch'] = branch

            code = serializer.validated_data.get('code')
            if not code:
                name = serializer.validated_data.get('name', '')
                prefix = name[:3].upper() if len(name) >= 3 else name.upper().ljust(3, 'X')
                total_projects = Project.objects.filter(company=user.company).count()
                new_code = f"{prefix}-{str(total_projects + 1).zfill(3)}"
                while Project.objects.filter(company=user.company, code__iexact=new_code).exists():
                    total_projects += 1
                    new_code = f"{prefix}-{str(total_projects + 1).zfill(3)}"
                save_kwargs['code'] = new_code

            project = serializer.save(**save_kwargs)

            if not _is_manager_or_admin(user) and project.owner != user:
                project.team_members.add(user)

            if project.work_model == 'workflow_based' and project.workflow_template:
                for stage_def in project.workflow_template.stages.filter(is_active=True).order_by('order'):
                    stage_instance = StageInstance.objects.create(
                        company=project.company,
                        project=project,
                        stage_definition=stage_def,
                        name=stage_def.name,
                        order=stage_def.order,
                        description=stage_def.description,
                        color=stage_def.color,
                        invoice_trigger=stage_def.invoice_trigger,
                        owner=project.owner,
                        planned_start_date=project.planned_start_date,
                        planned_end_date=project.planned_end_date,
                    )
                    for pt in stage_def.predefined_tasks.all():
                        Task.objects.create(
                            company=project.company,
                            project=project,
                            branch=project.branch,
                            stage_instance=stage_instance,
                            title=pt.name,
                            estimated_hours=pt.estimated_hours,
                            priority=pt.priority,
                            assignee=project.owner,
                            reviewer=pt.reviewer,
                            task_type=Task.TaskType.PREDEFINED,
                            status='created',
                            created_by=user,
                            planned_start_date=project.planned_start_date,
                            due_date=project.planned_end_date,
                        )
                    AuditEntry.objects.create(
                        company=project.company,
                        actor=user,
                        action='created',
                        object_type='StageInstance',
                        object_id=stage_instance.id,
                        object_repr=str(stage_instance),
                        parent_project_id=str(project.id),
                        parent_project_name=project.name,
                        after_value={'name': stage_instance.name, 'status': stage_instance.status},
                    )
            AuditEntry.objects.create(
                company=user.company,
                actor=user,
                action='created',
                object_type='Project',
                object_id=project.id,
                object_repr=str(project),
                after_value={
                    'name': project.name,
                    'code': project.code,
                    'client_name': project.client_name,
                    'status': project.status,
                    'owner': project.owner.full_name,
                },
            )
            if project.owner:
                try:
                    from apps.notifications.services import NotificationService
                    NotificationService.notify_project_assigned(project)
                except Exception as ex:
                    logger.error(f'Error sending project owner assignment notification: {ex}')
        except Exception as e:
            logger.error(f'Error in ProjectListAPIView.perform_create: {e}')
            raise e


class ProjectOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal project rows for dropdowns / filters (id + labels)."""
    serializer_class = ProjectOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'projects'
    pagination_class = None

    def get_queryset(self):
        return _project_list_base_queryset(
            self.request,
            annotate_task_counts=False,
            include_team=False,
            prefetch_stages=False,
            select_related_full=False,
        ).only(
            'id',
            'name',
            'code',
            'status',
            'planned_start_date',
            'planned_end_date',
            'client_name',
            'company_id',
            'branch_id',
            'created_at',
        )

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {
                'data': response.data,
                'status_code': status.HTTP_200_OK,
                'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK],
            },
            status=status.HTTP_200_OK,
        )


class ProjectDetailAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    branch_scope_strict = False

    def check_object_branch(self, obj):
        # Visibility is enforced by ScopedProjectQuerysetMixin (admin / membership /
        # assignment). Active org-unit must not 403 notification deep-links.
        return

    def perform_update(self, serializer):
        try:
            user = self.request.user
            old = self.get_object()
            old_owner_id = old.owner_id

            # Capture a human-readable snapshot before saving
            before = {
                'name':               old.name,
                'client_name':        old.client_name,
                'owner':              old.owner.full_name if old.owner else None,
                'status':             old.status,
                'planned_start_date': str(old.planned_start_date) if old.planned_start_date else None,
                'planned_end_date':   str(old.planned_end_date) if old.planned_end_date else None,
                'description':        old.description or '',
                'priority':           old.priority if hasattr(old, 'priority') else None,
                'estimated_hours':    str(old.estimated_hours) if getattr(old, 'estimated_hours', None) else None,
            }

            project = serializer.save()

            after = {
                'name':               project.name,
                'client_name':        project.client_name,
                'owner':              project.owner.full_name if project.owner else None,
                'status':             project.status,
                'planned_start_date': str(project.planned_start_date) if project.planned_start_date else None,
                'planned_end_date':   str(project.planned_end_date) if project.planned_end_date else None,
                'description':        project.description or '',
                'priority':           project.priority if hasattr(project, 'priority') else None,
                'estimated_hours':    str(project.estimated_hours) if getattr(project, 'estimated_hours', None) else None,
            }

            # Human-readable field labels for display in the Activity Log
            FIELD_LABELS = {
                'name':               'Project Name',
                'client_name':        'Client Name',
                'owner':              'Project Owner',
                'status':             'Status',
                'planned_start_date': 'Planned Start Date',
                'planned_end_date':   'Planned End Date',
                'description':        'Description',
                'priority':           'Priority',
                'estimated_hours':    'Estimated Hours',
            }

            changed_fields = [f for f in before if before[f] != after[f]]

            if changed_fields:
                # One AuditEntry per changed field for granular Activity Log rows
                for field in changed_fields:
                    AuditEntry.objects.create(
                        company             = user.company,
                        actor               = user,
                        action              = 'updated',
                        object_type         = 'Project',
                        object_id           = project.id,
                        object_repr         = str(project),
                        field_changed       = FIELD_LABELS.get(field, field),
                        previous_value      = before[field],
                        new_value           = after[field],
                        before_value        = before,
                        after_value         = after,
                        parent_project_id   = str(project.id),
                        parent_project_name = project.name,
                    )
            else:
                # No tracked fields changed — still log a generic update
                AuditEntry.objects.create(
                    company             = user.company,
                    actor               = user,
                    action              = 'updated',
                    object_type         = 'Project',
                    object_id           = project.id,
                    object_repr         = str(project),
                    before_value        = before,
                    after_value         = after,
                    parent_project_id   = str(project.id),
                    parent_project_name = project.name,
                )

            if old_owner_id != project.owner_id and project.owner:
                try:
                    from apps.notifications.services import NotificationService
                    NotificationService.notify_project_assigned(project)
                except Exception as ex:
                    logger.error(f'Error sending project reassignment notification: {ex}')
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.perform_update: {e}')
            raise e

    def perform_destroy(self, instance):
        try:
            from django.db import transaction
            user = self.request.user
            instance_id = str(instance.id)
            instance_repr = str(instance)
            company = user.company
            with transaction.atomic():
                instance.delete()
                AuditEntry.objects.create(
                    company=company, actor=user, action='deleted',
                    object_type='Project', object_id=instance_id, object_repr=instance_repr
                )
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.perform_destroy: {e}')
            raise e
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            self.assert_can_manage_project(instance)
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK, 'data': serializer.data}, status=status.HTTP_200_OK)
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            from rest_framework.exceptions import PermissionDenied
            if isinstance(e, PermissionDenied):
                return Response({'detail': str(e.detail)}, status=status.HTTP_403_FORBIDDEN)
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    def destroy(self, request, *args, **kwargs):
        from apps.tenancy.permissions import require_erp_action
        from django.db.models import ProtectedError
        
        if not require_erp_action(request, 'projects', 'delete', role_fallback=lambda u: u.role in ['admin', 'manager']):
            return Response({'detail': 'You do not have permission to delete this project.'}, status=status.HTTP_403_FORBIDDEN)
            
        try:
            instance = self.get_object()
            self.assert_can_manage_project(instance)
            self.perform_destroy(instance)
            return Response({'status': 'success', 'message': "Project deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)
        except ProtectedError as e:
            return Response({'detail': 'Cannot delete project because it contains active tasks, subtasks, or other linked resources.'}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'Error during project deletion: {e}')
            return Response({'detail': "Something went wrong while deleting the project."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class ProjectArchiveAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def archive(self, request, pk=None):
        try:
            project = self.get_object()
            self.assert_can_manage_project(project)
            if project.status == 'archived':
                return Response({'detail': 'Project is already archived.'}, status=400)
            old_status = project.status
            project.status = 'archived'
            project.archived_at = timezone.now()
            project.save(update_fields=['status', 'archived_at'])
            AuditEntry.objects.create(company=request.user.company, actor=request.user, action='archived', object_type='Project', object_id=project.id, object_repr=str(project), before_value={'status': old_status}, after_value={'status': 'archived'})
            return Response({'detail': 'Project archived successfully.', 'status': 'archived'})
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.archive: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.archive(request, *args, **kwargs)

class ProjectReopenAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def reopen(self, request, pk=None):
        try:
            project = self.get_object()
            self.assert_can_manage_project(project)
            if project.status != 'archived':
                return Response({'detail': 'Only archived projects can be reopened.'}, status=400)
            project.status = 'active'
            project.archived_at = None
            project.save(update_fields=['status', 'archived_at'])
            AuditEntry.objects.create(company=request.user.company, actor=request.user, action='reopened', object_type='Project', object_id=project.id, object_repr=str(project), before_value={'status': 'archived'}, after_value={'status': 'active'})
            return Response({'detail': 'Project reopened successfully.', 'status': 'active'})
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.reopen: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reopen(request, *args, **kwargs)

class ProjectUpdateStatusAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'

    # Stages/tasks already finished or frozen are left alone when cascading hold/cancel.
    _STAGE_SKIP = {
        StageInstance.StageStatus.COMPLETED,
        StageInstance.StageStatus.SKIPPED,
        StageInstance.StageStatus.CANCELLED,
    }
    _TASK_SKIP = {TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.ARCHIVED}

    def update_status(self, request, pk=None):
        try:
            project = self.get_object()
            self.assert_can_manage_project(project)
            new_status = request.data.get('status')
            if not new_status:
                return Response({'detail': 'status field is required.'}, status=400)
            if new_status not in dict(Project._meta.get_field('status').choices):
                return Response({'detail': f'Invalid status: {new_status}'}, status=400)
            if not project.can_transition_to(new_status):
                return Response(
                    {
                        'detail': f'Cannot transition from "{project.status}" to "{new_status}".',
                        'allowed': ALLOWED_STATUS_TRANSITIONS.get(project.status, []),
                    },
                    status=400,
                )

            on_hold_reason_id = request.data.get('on_hold_reason') or None
            on_hold_reason_text = str(request.data.get('on_hold_reason_text') or '').strip()
            cancellation_reason = str(request.data.get('cancellation_reason') or '').strip()

            if new_status == 'on_hold':
                # Prefer configured status-reason; free-text alone is also accepted.
                if not on_hold_reason_id and not on_hold_reason_text:
                    return Response(
                        {'detail': 'A reason is required before putting a project on hold.'},
                        status=400,
                    )
            if new_status == 'cancelled':
                if not cancellation_reason:
                    return Response(
                        {'detail': 'A reason is required before cancelling a project.'},
                        status=400,
                    )

            old_status = project.status
            cascaded = {'stages': 0, 'tasks': 0, 'subtasks': 0}

            with transaction.atomic():
                project.status = new_status
                # Stamp actual start on first move into an active lifecycle.
                if new_status in ('active', 'in_progress') and not project.actual_start_date:
                    project.actual_start_date = timezone.now().date()
                if new_status == 'completed':
                    project.completed_at = timezone.now()
                    if not project.actual_end_date:
                        project.actual_end_date = timezone.now().date()
                    if not project.actual_start_date:
                        project.actual_start_date = (
                            project.planned_start_date
                            or timezone.now().date()
                        )
                if new_status in ('active', 'in_progress') and old_status == 'completed':
                    project.actual_end_date = None
                    project.completed_at = None
                if new_status == 'archived':
                    project.archived_at = timezone.now()

                if new_status == 'on_hold':
                    project.on_hold_reason_id = on_hold_reason_id
                    project.on_hold_reason_text = on_hold_reason_text
                    cascaded = self._cascade_hold(
                        project,
                        on_hold_reason_id=on_hold_reason_id,
                        on_hold_reason_text=on_hold_reason_text,
                        actor=request.user,
                    )
                elif new_status == 'cancelled':
                    project.cancellation_reason = cancellation_reason
                    cascaded = self._cascade_cancel(
                        project,
                        cancellation_reason=cancellation_reason,
                        actor=request.user,
                    )
                elif old_status == 'on_hold' and new_status in ('active', 'in_progress'):
                    # Leaving hold resumes child stages/tasks that were held with the project.
                    project.on_hold_reason_id = None
                    project.on_hold_reason_text = ''
                    cascaded = self._cascade_resume_from_hold(project, actor=request.user)

                project.save()
                AuditEntry.objects.create(
                    company=request.user.company,
                    actor=request.user,
                    action='status_changed',
                    object_type='Project',
                    object_id=project.id,
                    object_repr=str(project),
                    field_changed='status',
                    previous_value=old_status,
                    new_value=new_status,
                    change_reason=on_hold_reason_text or cancellation_reason or None,
                    before_value={'status': old_status},
                    after_value={
                        'status': new_status,
                        'cascaded_stages': cascaded['stages'],
                        'cascaded_tasks': cascaded['tasks'],
                        'cascaded_subtasks': cascaded['subtasks'],
                    },
                    parent_project_id=str(project.id),
                    parent_project_name=project.name,
                )

            return Response({
                'detail': f'Status updated to {new_status}.',
                'status': new_status,
                'cascaded': cascaded,
            })
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.update_status: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

    def _cascade_hold(self, project, *, on_hold_reason_id, on_hold_reason_text, actor):
        stage_qs = project.stage_instances.exclude(status__in=self._STAGE_SKIP)
        stages = stage_qs.update(
            status=StageInstance.StageStatus.ON_HOLD,
            on_hold_reason_id=on_hold_reason_id,
            on_hold_reason_text=on_hold_reason_text or '',
        )

        task_qs = project.tasks.exclude(status__in=self._TASK_SKIP)
        tasks = task_qs.update(
            status=TaskStatus.ON_HOLD,
            on_hold_reason_id=on_hold_reason_id,
            on_hold_reason_text=on_hold_reason_text or '',
            last_updated_by=actor,
        )

        sub_qs = Subtask.objects.filter(task__project=project).exclude(status__in=self._TASK_SKIP)
        subtasks = sub_qs.update(
            status=TaskStatus.ON_HOLD,
            on_hold_reason_id=on_hold_reason_id,
            on_hold_reason_text=on_hold_reason_text or '',
            last_updated_by=actor,
        )
        return {'stages': stages, 'tasks': tasks, 'subtasks': subtasks}

    def _cascade_cancel(self, project, *, cancellation_reason, actor):
        stage_qs = project.stage_instances.exclude(status__in=self._STAGE_SKIP)
        stages = stage_qs.update(
            status=StageInstance.StageStatus.CANCELLED,
            cancellation_reason=cancellation_reason,
        )

        task_qs = project.tasks.exclude(status__in=self._TASK_SKIP)
        tasks = task_qs.update(
            status=TaskStatus.CANCELLED,
            cancellation_reason=cancellation_reason,
            cancelled_by=actor,
            last_updated_by=actor,
        )

        sub_qs = Subtask.objects.filter(task__project=project).exclude(status__in=self._TASK_SKIP)
        subtasks = sub_qs.update(
            status=TaskStatus.CANCELLED,
            cancellation_reason=cancellation_reason,
            last_updated_by=actor,
        )
        return {'stages': stages, 'tasks': tasks, 'subtasks': subtasks}

    def _cascade_resume_from_hold(self, project, *, actor):
        """Resume only items currently On Hold (leave completed/cancelled/etc. untouched)."""
        stage_resume = Case(
            When(Q(completion_percentage__gt=0) | Q(actual_start_date__isnull=False), then=Value(StageInstance.StageStatus.IN_PROGRESS)),
            default=Value(StageInstance.StageStatus.NOT_STARTED),
            output_field=CharField(),
        )
        stages = project.stage_instances.filter(status=StageInstance.StageStatus.ON_HOLD).update(
            status=stage_resume,
            on_hold_reason=None,
            on_hold_reason_text='',
        )

        task_resume = Case(
            When(Q(completion_percentage__gt=0) | Q(actual_start_date__isnull=False), then=Value(TaskStatus.IN_PROGRESS)),
            default=Value(TaskStatus.CREATED),
            output_field=CharField(),
        )
        tasks = project.tasks.filter(status=TaskStatus.ON_HOLD).update(
            status=task_resume,
            on_hold_reason=None,
            on_hold_reason_text='',
            last_updated_by=actor,
        )

        sub_resume = Case(
            When(completion_percentage__gt=0, then=Value(TaskStatus.IN_PROGRESS)),
            default=Value(TaskStatus.CREATED),
            output_field=CharField(),
        )
        subtasks = Subtask.objects.filter(task__project=project, status=TaskStatus.ON_HOLD).update(
            status=sub_resume,
            on_hold_reason=None,
            on_hold_reason_text='',
            last_updated_by=actor,
        )
        return {'stages': stages, 'tasks': tasks, 'subtasks': subtasks}

    def post(self, request, *args, **kwargs):
        return self.update_status(request, *args, **kwargs)

class ProjectTeamMembersAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def team_members(self, request, pk=None):
        try:
            project = self.get_object()
            members = project.team_members.select_related('department', 'designation').all()
            return Response(TeamMemberSerializer(members, many=True).data)
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.team_members: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.team_members(request, *args, **kwargs)

class ProjectAddTeamMemberAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def add_team_member(self, request, pk=None):
        try:
            project = self.get_object()
            self.assert_can_manage_project(project)
            if project.is_archived:
                return Response({'detail': 'Cannot modify an archived project.'}, status=400)
            user_id = request.data.get('user_id')
            if not user_id:
                return Response({'detail': 'user_id is required.'}, status=400)
            try:
                member = User.objects.get(id=user_id, company=request.user.company, is_active=True)
            except User.DoesNotExist:
                return Response({'detail': 'Active user not found in your company.'}, status=404)
            if project.team_members.filter(id=member.id).exists():
                return Response({'detail': 'User is already a team member.'}, status=400)
            project.team_members.add(member)
            AuditEntry.objects.create(company=request.user.company, actor=request.user, action='team_member_added', object_type='Project', object_id=project.id, object_repr=str(project), after_value={'added_user': member.full_name, 'email': member.email})
            try:
                from apps.notifications.services import NotificationService
                NotificationService.notify_project_member_added(project, member)
            except Exception:
                pass
            return Response({'detail': f'{member.full_name} added to the project team.'})
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.add_team_member: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.add_team_member(request, *args, **kwargs)

class ProjectRemoveTeamMemberAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def remove_team_member(self, request, pk=None):
        try:
            project = self.get_object()
            self.assert_can_manage_project(project)
            if project.is_archived:
                return Response({'detail': 'Cannot modify an archived project.'}, status=400)
            user_id = request.data.get('user_id')
            if not user_id:
                return Response({'detail': 'user_id is required.'}, status=400)
            try:
                member = User.objects.get(id=user_id, company=request.user.company)
            except User.DoesNotExist:
                return Response({'detail': 'User not found.'}, status=404)
            if not project.team_members.filter(id=member.id).exists():
                return Response({'detail': 'User is not a team member of this project.'}, status=400)
            project.team_members.remove(member)
            AuditEntry.objects.create(company=request.user.company, actor=request.user, action='team_member_removed', object_type='Project', object_id=project.id, object_repr=str(project), after_value={'removed_user': member.full_name, 'email': member.email})
            return Response({'detail': f'{member.full_name} removed from the project team.'})
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.remove_team_member: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.remove_team_member(request, *args, **kwargs)

class ProjectBulkUploadAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'

    REQUIRED_PROJECT_COLUMNS = [
        'Project Name', 'Project Code', 'Client Name', 'Product Type', 'Work Model',
        'Workflow Template', 'Project Owner', 'Status', 'Priority',
    ]

    def _instantiate_workflow_stages(self, project, stage_defs, request):
        """
        Create stage instances + predefined tasks for a bulk-imported project.
        Uses bulk_create to avoid per-row Task.save() signals (stage/project
        recalculation) which otherwise time out reverse proxies on 100+ rows.
        """
        import uuid

        stage_rows = [
            StageInstance(
                company=project.company,
                project=project,
                stage_definition=stage_def,
                name=stage_def.name,
                order=stage_def.order,
                description=stage_def.description or '',
                color=stage_def.color or '',
                invoice_trigger=stage_def.invoice_trigger,
                owner=project.owner,
                planned_start_date=project.planned_start_date,
                planned_end_date=project.planned_end_date,
            )
            for stage_def in stage_defs
        ]
        # PostgreSQL returns PKs on the instances after bulk_create.
        created_stages = StageInstance.objects.bulk_create(stage_rows)

        task_rows = []
        for stage_instance, stage_def in zip(created_stages, stage_defs):
            for pt in stage_def.predefined_tasks.all():
                task_rows.append(Task(
                    company=project.company,
                    project=project,
                    branch=project.branch,
                    stage_instance=stage_instance,
                    title=pt.name,
                    task_code=f"BLK-{uuid.uuid4().hex[:12].upper()}",
                    estimated_hours=pt.estimated_hours,
                    priority=pt.priority,
                    assignee=project.owner,
                    reviewer=pt.reviewer,
                    task_type=Task.TaskType.PREDEFINED,
                    status='created',
                    created_by=request.user,
                    planned_start_date=project.planned_start_date,
                    due_date=project.planned_end_date,
                ))
        if task_rows:
            Task.objects.bulk_create(task_rows)

        # One progress pass after all tasks exist (signals were skipped by bulk_create).
        try:
            project.recalculate_progress()
        except Exception:
            logger.exception('bulk_upload progress recalculation failed for project %s', project.id)

    def bulk_upload(self, request):
        from zitrflow_backend.bulk_upload import (
            bulk_error_response,
            cell_str,
            format_validation_error,
            missing_required_columns,
            parse_optional_date,
            read_upload_dataframe,
        )
        from django.utils import timezone as dj_timezone

        if 'file' not in request.FILES:
            return Response({'detail': 'No file uploaded.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            df = read_upload_dataframe(request.FILES['file'])
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'Error reading file in Project bulk_upload: {e}')
            return Response(
                {'detail': f'Error reading file: {str(e)}. Use "Download Sample CSV" for the correct template.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Flexible header aliases for compatibility
        if 'Owner Email' in df.columns and 'Project Owner' not in df.columns:
            df.rename(columns={'Owner Email': 'Project Owner'}, inplace=True)
        elif 'Owner' in df.columns and 'Project Owner' not in df.columns:
            df.rename(columns={'Owner': 'Project Owner'}, inplace=True)

        if 'Code' in df.columns and 'Project Code' not in df.columns:
            df.rename(columns={'Code': 'Project Code'}, inplace=True)
        elif 'Project Code' not in df.columns:
            df['Project Code'] = ''

        missing = missing_required_columns(df, self.REQUIRED_PROJECT_COLUMNS)
        if missing:
            return Response(
                {
                    'detail': (
                        f'Missing required columns: {", ".join(missing)}. '
                        f'Expected columns: {", ".join(self.REQUIRED_PROJECT_COLUMNS)}.'
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if df.empty:
            return Response({'detail': 'The uploaded file has no data rows.'}, status=status.HTTP_400_BAD_REQUEST)

        company = request.user.company
        errors = []
        prepared_rows = []
        seen_names = set()
        seen_codes = set()

        product_type_cache = {}
        workflow_cache = {}
        owner_cache = {}
        stage_defs_cache = {}

        status_map = {
            'draft': 'draft', 'active': 'active', 'in progress': 'in_progress',
            'in_progress': 'in_progress', 'on hold': 'on_hold', 'on_hold': 'on_hold',
            'completed': 'completed', 'archived': 'archived', 'cancelled': 'cancelled',
        }
        priority_map = {'low': 'low', 'medium': 'medium', 'high': 'high', 'critical': 'critical'}

        # Phase 1 — validate every row (no writes) so users get full row/field feedback
        for index, row in df.iterrows():
            row_num = int(index) + 2
            name = cell_str(row, 'Project Name')
            code = cell_str(row, 'Project Code') or cell_str(row, 'Code')
            client_name = cell_str(row, 'Client Name')
            product_type_name = cell_str(row, 'Product Type')
            work_model = cell_str(row, 'Work Model').lower()
            workflow_template_name = cell_str(row, 'Workflow Template')
            owner_val = cell_str(row, 'Project Owner') or cell_str(row, 'Owner Email') or cell_str(row, 'Owner')
            proj_status = cell_str(row, 'Status').lower() or 'draft'
            priority = cell_str(row, 'Priority').lower() or 'medium'

            if not name:
                errors.append(f'Row {row_num}: Project Name is required.')
                continue

            name_key = name.replace(' ', '').lower()
            if name_key in seen_names:
                errors.append(f"Row {row_num}: Project Name '{name}' is duplicated in this file.")
                continue
            seen_names.add(name_key)

            try:
                validate_unique_name_ignore_space_case(
                    Project, 'name', name, None, company,
                    error_message=f"A Project with this name already exists.",
                )
            except ValidationError as e:
                errors.append(
                    f"Row {row_num}: Project Name '{name}' — {format_validation_error(e)}"
                )
                continue

            if code:
                code_key = code.lower()
                if code_key in seen_codes:
                    errors.append(f"Row {row_num}: Project Code '{code}' is duplicated in this file.")
                    continue
                seen_codes.add(code_key)
                if Project.objects.filter(company=company, code__iexact=code).exists():
                    errors.append(f"Row {row_num}: Project Code '{code}' already exists.")
                    continue

            if not client_name:
                errors.append(f'Row {row_num}: Client Name is required.')
                continue
            if not product_type_name:
                errors.append(f'Row {row_num}: Product Type is required.')
                continue
            if not owner_val:
                errors.append(f'Row {row_num}: Project Owner is required.')
                continue
            if work_model not in ('task_based', 'workflow_based'):
                errors.append(
                    f"Row {row_num}: Work Model must be 'task_based' or 'workflow_based' "
                    f"(got '{work_model or '(empty)'}')."
                )
                continue

            pt_key = product_type_name.lower()
            if pt_key not in product_type_cache:
                try:
                    product_type_cache[pt_key] = ProductType.objects.get(
                        company=company, name__iexact=product_type_name, is_active=True
                    )
                except ProductType.DoesNotExist:
                    product_type_cache[pt_key] = None
                except ProductType.MultipleObjectsReturned:
                    errors.append(
                        f"Row {row_num}: Product Type '{product_type_name}' matches multiple "
                        f"active records. Rename duplicates in Configuration and retry."
                    )
                    continue
            product_type = product_type_cache[pt_key]
            if product_type is None:
                errors.append(f"Row {row_num}: Active Product Type '{product_type_name}' not found.")
                continue
            if product_type.work_model != work_model:
                errors.append(
                    f"Row {row_num}: Work Model '{work_model}' does not match Product Type "
                    f"'{product_type_name}' which is '{product_type.work_model}'."
                )
                continue

            workflow_template = None
            stage_defs = []
            if work_model == 'workflow_based':
                if not workflow_template_name:
                    errors.append(
                        f'Row {row_num}: Workflow Template is required for workflow_based projects.'
                    )
                    continue
                wf_key = (product_type.id, workflow_template_name.lower())
                if wf_key not in workflow_cache:
                    qs = WorkflowTemplate.objects.filter(
                        company=company,
                        product_types=product_type,
                        name__iexact=workflow_template_name,
                        is_active=True,
                    ).prefetch_related('stages__predefined_tasks')
                    matches = list(qs[:2])
                    if len(matches) == 0:
                        workflow_cache[wf_key] = None
                    elif len(matches) > 1:
                        workflow_cache[wf_key] = 'ambiguous'
                    else:
                        workflow_cache[wf_key] = matches[0]
                cached_wf = workflow_cache[wf_key]
                if cached_wf is None:
                    errors.append(
                        f"Row {row_num}: Active Workflow Template '{workflow_template_name}' "
                        f"not found for Product Type '{product_type_name}'."
                    )
                    continue
                if cached_wf == 'ambiguous':
                    errors.append(
                        f"Row {row_num}: Workflow Template '{workflow_template_name}' matches "
                        f"multiple active templates for this product type."
                    )
                    continue
                workflow_template = cached_wf
                if workflow_template.id not in stage_defs_cache:
                    stage_defs_cache[workflow_template.id] = list(
                        workflow_template.stages.filter(is_active=True).order_by('order')
                    )
                stage_defs = stage_defs_cache[workflow_template.id]
                if not stage_defs:
                    errors.append(
                        f"Row {row_num}: Workflow Template '{workflow_template_name}' has no "
                        f"active stages. Add stages before importing projects."
                    )
                    continue

            owner_key = owner_val.lower()
            if owner_key not in owner_cache:
                try:
                    user_match = User.objects.filter(
                        company=company, email__iexact=owner_val, is_active=True
                    ).first()
                    if not user_match:
                        user_match = User.objects.filter(
                            company=company, full_name__iexact=owner_val, is_active=True
                        ).first()
                    if not user_match:
                        user_match = User.objects.filter(
                            company=company, username__iexact=owner_val, is_active=True
                        ).first()
                    owner_cache[owner_key] = user_match
                except Exception:
                    owner_cache[owner_key] = None
            owner = owner_cache[owner_key]
            if owner is None:
                errors.append(f"Row {row_num}: Active user '{owner_val}' not found as Project Owner.")
                continue

            # Optional date columns; default to today when omitted so Overview/stages/tasks stay populated.
            today = dj_timezone.now().date()
            try:
                planned_start = parse_optional_date(
                    row, 'Planned Start Date', 'Start Date', 'Project Start Date'
                )
                planned_end = parse_optional_date(
                    row, 'Planned End Date', 'End Date', 'Due Date', 'Project End Date'
                )
            except ValueError as de:
                errors.append(f'Row {row_num}: {de}')
                continue
            if not planned_start:
                planned_start = today
            if not planned_end:
                planned_end = planned_start
            if planned_end < planned_start:
                errors.append(
                    f'Row {row_num}: Planned End Date ({planned_end}) cannot be before '
                    f'Planned Start Date ({planned_start}).'
                )
                continue

            prepared_rows.append({
                'row_num': row_num,
                'name': name,
                'code': code,
                'client_name': client_name,
                'product_type': product_type,
                'work_model': work_model,
                'workflow_template': workflow_template,
                'stage_defs': stage_defs,
                'owner': owner,
                'mapped_status': status_map.get(proj_status, 'draft'),
                'mapped_priority': priority_map.get(priority, 'medium'),
                'planned_start_date': planned_start,
                'planned_end_date': planned_end,
            })

        if errors:
            return bulk_error_response(errors)

        # Phase 2 — create (single transaction; roll back all if any create fails)
        success_count = 0
        total_projects = Project.objects.filter(company=company).count()
        branch = default_branch_for_create(request)

        try:
            with transaction.atomic():
                for item in prepared_rows:
                    row_num = item['row_num']
                    name = item['name']
                    code = item.get('code')
                    if not code:
                        if len(name) >= 3:
                            prefix = name[:3].upper()
                        else:
                            prefix = name.upper().ljust(3, 'X')
                        total_projects += 1
                        code = f"{prefix}-{str(total_projects).zfill(3)}"
                        while Project.objects.filter(company=company, code__iexact=code).exists() or code.lower() in seen_codes:
                            total_projects += 1
                            code = f"{prefix}-{str(total_projects).zfill(3)}"
                        seen_codes.add(code.lower())

                    try:
                        project = Project.objects.create(
                            company=company,
                            name=name,
                            code=code,
                            client_name=item['client_name'],
                            product_type=item['product_type'],
                            work_model=item['work_model'],
                            workflow_template=item['workflow_template'],
                            owner=item['owner'],
                            status=item['mapped_status'],
                            priority=item['mapped_priority'],
                            planned_start_date=item['planned_start_date'],
                            planned_end_date=item['planned_end_date'],
                            branch=branch,
                            created_by=request.user,
                        )
                        AuditEntry.objects.create(
                            company=company,
                            actor=request.user,
                            action='created',
                            object_type='Project',
                            object_id=project.id,
                            object_repr=str(project),
                            after_value={'name': name, 'code': code, 'via': 'bulk_upload'},
                        )
                        if item['work_model'] == 'workflow_based' and item['stage_defs']:
                            self._instantiate_workflow_stages(project, item['stage_defs'], request)
                        try:
                            from apps.notifications.services import NotificationService
                            NotificationService.notify_project_assigned(project)
                        except Exception:
                            pass
                        success_count += 1
                    except Exception as ex:
                        logger.exception(f'Project bulk_upload create failed at row {row_num}')
                        raise ValidationError(
                            f"Row {row_num}: Could not create project '{name}' — {str(ex)}"
                        )
        except ValidationError as e:
            return bulk_error_response([format_validation_error(e)])
        except Exception as e:
            logger.exception('Error in Project bulk_upload create phase')
            return Response(
                {
                    'detail': 'Import failed while saving projects.',
                    'errors': [f'Unexpected error during save: {str(e)}'],
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {'detail': f'Successfully imported {success_count} projects.'},
            status=status.HTTP_201_CREATED,
        )

    def post(self, request, *args, **kwargs):
        return self.bulk_upload(request, *args, **kwargs)

class ProjectActivityHistoryAPIView(ScopedProjectQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProjectSerializer
    queryset = Project.objects.prefetch_related('tasks')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def activity_history(self, request, pk=None):
        try:
            # ScopedProjectQuerysetMixin already 404s if user cannot access the project.
            # Anyone who can open the project sees its full related activity history.
            project = self.get_object()

            q_filters = Q(object_type='Project', object_id=project.id)
            q_filters |= Q(parent_project_id=str(project.id))

            # Backward compatibility for old activities missing parent_project_id
            task_ids = [str(id) for id in Task.objects.filter(project=project).values_list('id', flat=True)]
            subtask_ids = [str(id) for id in Subtask.objects.filter(task__project=project).values_list('id', flat=True)]
            stage_ids = [str(id) for id in StageInstance.objects.filter(project=project).values_list('id', flat=True)]

            if task_ids:
                q_filters |= Q(object_type='Task', object_id__in=task_ids)
            if subtask_ids:
                q_filters |= Q(object_type='Subtask', object_id__in=subtask_ids)
            if stage_ids:
                q_filters |= Q(object_type='StageInstance', object_id__in=stage_ids)

            entries = AuditEntry.objects.filter(q_filters, company=request.user.company).select_related('actor').order_by('-created_at')
            # Optional limit (Overview preview uses ?limit=15) — avoids serializing full history.
            limit_raw = request.query_params.get('limit')
            if limit_raw is not None:
                try:
                    entries = entries[:min(max(int(limit_raw), 1), 500)]
                except (TypeError, ValueError):
                    pass
            data = [{'id': str(e.id), 'actor': e.actor.full_name if e.actor else 'System', 'actor_role': e.actor.role if e.actor else None, 'action': e.action, 'object_type': e.object_type, 'object_id': e.object_id, 'object_repr': e.object_repr, 'before_value': e.before_value, 'after_value': e.after_value, 'timestamp': e.created_at.isoformat()} for e in entries]
            return Response(data)
        except Exception as e:
            logger.error(f'Error in ProjectViewSet.activity_history: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.activity_history(request, *args, **kwargs)


class StageInstanceListAPIView(generics.ListCreateAPIView):
    serializer_class = StageInstanceSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'

    def get_serializer_class(self):
        # GET list → flat stages (no nested tasks); POST create still uses full serializer
        if self.request.method == 'GET':
            return StageInstanceListSerializer
        return StageInstanceSerializer

    def get_queryset(self):
        user = self.request.user
        if not user.is_authenticated or not user.company:
            return StageInstance.objects.none()
        qs = StageInstance.objects.filter(company=user.company).select_related(
            'project', 'owner',
        )
        project_id = self.request.query_params.get('project')
        if project_id:
            qs = qs.filter(project_id=project_id)
        qs = scope_stage_instances_to_user(qs, user)
        # Same policy as projects: membership/admin scope only (no org-unit hide).
        return qs
    def perform_create(self, serializer):
        try:
            user = self.request.user
            stage = serializer.save(company=user.company)

            # Create a StageDefinition blueprint so the stage is visible
            # in Configuration > Stages and predefined_tasks are linkable.
            stage_def = StageDefinition.objects.create(
                company=user.company,
                branch=stage.project.branch if stage.project else None,
                name=stage.name,
                order=stage.order,
                description=stage.description,
                color=stage.color,
                invoice_trigger=stage.invoice_trigger,
                created_by=user,
                last_modified_by=user,
            )
            stage.stage_definition = stage_def
            stage.save(update_fields=['stage_definition'])

            # Create PredefinedTask blueprints + actual Task records
            predefined_tasks_input = self.request.data.get('predefined_tasks_input', [])
            project = stage.project
            if predefined_tasks_input and isinstance(predefined_tasks_input, list):
                for pt_data in predefined_tasks_input:
                    name = (pt_data.get('name') or '').strip()
                    if not name:
                        continue
                    est_hours = pt_data.get('estimated_hours')
                    priority = pt_data.get('priority', 'medium')
                    is_mandatory = pt_data.get('is_mandatory', True)

                    # Blueprint predefined task on the StageDefinition
                    PredefinedTask.objects.create(
                        company=user.company,
                        stage=stage_def,
                        name=name,
                        estimated_hours=est_hours,
                        priority=priority,
                        is_mandatory=is_mandatory,
                        created_by=user,
                        last_modified_by=user,
                    )

                    # Execution-layer task on the project
                    Task.objects.create(
                        company=user.company,
                        project=project,
                        branch=project.branch,
                        stage_instance=stage,
                        title=name,
                        estimated_hours=est_hours,
                        priority=priority,
                        assignee=project.owner,
                        task_type=Task.TaskType.PREDEFINED,
                        is_mandatory=is_mandatory,
                        status='created',
                        created_by=user,
                        planned_start_date=project.planned_start_date,
                        due_date=project.planned_end_date,
                    )

            AuditEntry.objects.create(company=stage.company, actor=user, action='created', object_type='StageInstance', object_id=stage.id, object_repr=str(stage), parent_project_id=str(project.id) if project else None, parent_project_name=project.name if project else None, after_value={'name': stage.name, 'status': stage.status})
        except Exception as e:
            logger.error(f'Error in StageInstanceViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='project__branch_id', strict=False)
        return obj


class StageInstanceOptionsAPIView(generics.ListAPIView):
    """Minimal stage-instance rows for dropdowns / pickers."""
    serializer_class = StageInstanceOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'projects'
    pagination_class = None

    def get_queryset(self):
        user = self.request.user
        if not user.is_authenticated or not user.company:
            return StageInstance.objects.none()
        qs = StageInstance.objects.filter(company=user.company).select_related('project')
        project_id = self.request.query_params.get('project')
        if project_id:
            qs = qs.filter(project_id=project_id)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(project__name__icontains=search))
        qs = scope_stage_instances_to_user(qs, user)
        return qs.order_by('order', 'name')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
            status=status.HTTP_200_OK,
        )


class StageInstanceDetailAPIView(ScopedStageInstanceQuerysetMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = StageInstanceSerializer
    queryset = StageInstance.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'

    def perform_update(self, serializer):
        """Save the stage and write per-field AuditEntry rows."""
        user = self.request.user
        inst = serializer.instance

        # Capture BEFORE state
        old_owner      = inst.owner
        old_start_date = inst.planned_start_date
        old_end_date   = inst.planned_end_date
        old_status     = inst.status

        stage = serializer.save()

        # Actual dates reflect real work — never pre-copy Planned End.
        date_fields = []
        if stage.status == 'in_progress':
            if not stage.actual_start_date:
                stage.actual_start_date = timezone.now().date()
                date_fields.append('actual_start_date')
            # Clear legacy Planned→Actual End mirrors while the stage is open,
            # unless the client explicitly sent a different actual_end_date.
            sent_actual_end = 'actual_end_date' in getattr(serializer, 'validated_data', {})
            if (
                stage.actual_end_date
                and not sent_actual_end
                and (not stage.planned_end_date or stage.actual_end_date == stage.planned_end_date)
            ):
                stage.actual_end_date = None
                date_fields.append('actual_end_date')
        elif stage.status == 'completed' and old_status != 'completed':
            if not stage.actual_end_date:
                stage.actual_end_date = timezone.now().date()
                date_fields.append('actual_end_date')
            if not stage.actual_start_date:
                stage.actual_start_date = timezone.now().date()
                date_fields.append('actual_start_date')
        if date_fields:
            stage.save(update_fields=[*date_fields, 'updated_at'] if hasattr(stage, 'updated_at') else date_fields)

        def _name(u):
            return getattr(u, 'full_name', None) or str(u) if u else None

        proj_id   = str(stage.project_id) if stage.project_id else None
        proj_name = stage.project.name if stage.project_id and stage.project else None

        # Re-assign stage tasks to the new owner. Use per-task save (not
        # QuerySet.update) so notifications fire, and write an explicit
        # "assigned" AuditEntry for each task whose assignee actually changed.
        if old_owner != stage.owner and stage.owner is not None:
            new_owner = stage.owner
            new_owner_name = _name(new_owner)
            tasks_to_reassign = list(
                stage.tasks.exclude(assignee_id=new_owner.id).select_related('assignee', 'project')
            )
            for task in tasks_to_reassign:
                prev_assignee = task.assignee
                prev_name = _name(prev_assignee)
                task.assignee = new_owner
                # View writes precise 'assigned' rows; skip signal's coarse 'updated'
                task._skip_audit_signal = True
                update_fields = ['assignee']
                if hasattr(task, 'last_updated_by_id'):
                    task.last_updated_by = user
                    update_fields.append('last_updated_by')
                try:
                    task.save(update_fields=update_fields)
                except Exception as ex:
                    logger.error(f'[stage_owner] Failed to reassign task {task.id}: {ex}')
                    continue
                try:
                    AuditEntry.objects.create(
                        company             = user.company,
                        actor               = user,
                        action              = 'assigned',
                        object_type         = 'Task',
                        object_id           = str(task.id),
                        object_repr         = task.title,
                        field_changed       = 'Task Assignee',
                        previous_value      = prev_name,
                        new_value           = new_owner_name,
                        change_reason       = f'Reassigned via stage owner change ({stage.name})',
                        parent_project_id   = proj_id,
                        parent_project_name = proj_name,
                    )
                except Exception as ex:
                    logger.error(f'[activity_log] Failed to create task assigned audit for {task.id}: {ex}')

        if stage.planned_start_date:
            stage.tasks.filter(planned_start_date__lt=stage.planned_start_date).update(planned_start_date=stage.planned_start_date)
        if stage.planned_end_date:
            stage.tasks.filter(due_date__gt=stage.planned_end_date).update(due_date=stage.planned_end_date)
        for t in stage.tasks.filter(due_date__lt=F('planned_start_date')):
            t.due_date = t.planned_start_date
            t.save(update_fields=['due_date'])

        FIELD_DIFFS = [
            ('Stage Owner',
             _name(old_owner),
             _name(stage.owner),
             'assigned'),
            ('Planned Start Date',
             str(old_start_date) if old_start_date else None,
             str(stage.planned_start_date) if stage.planned_start_date else None,
             'rescheduled'),
            ('Planned End Date',
             str(old_end_date) if old_end_date else None,
             str(stage.planned_end_date) if stage.planned_end_date else None,
             'rescheduled'),
        ]

        logged_any = False
        try:
            for field_label, prev_val, new_val, action_type in FIELD_DIFFS:
                if prev_val != new_val:
                    AuditEntry.objects.create(
                        company             = user.company,
                        actor               = user,
                        action              = action_type,
                        object_type         = 'StageInstance',
                        object_id           = str(stage.id),
                        object_repr         = str(stage),
                        field_changed       = field_label,
                        previous_value      = prev_val,
                        new_value           = new_val,
                        parent_project_id   = proj_id,
                        parent_project_name = proj_name,
                    )
                    logged_any = True

            if not logged_any:
                # Nothing tracked changed — still log a generic updated entry
                AuditEntry.objects.create(
                    company             = user.company,
                    actor               = user,
                    action              = 'updated',
                    object_type         = 'StageInstance',
                    object_id           = str(stage.id),
                    object_repr         = str(stage),
                    parent_project_id   = proj_id,
                    parent_project_name = proj_name,
                )
        except Exception as ex:
            logger.error(f'[activity_log] Failed to create stage audit entries: {ex}')

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK, 'data': serializer.data}, status=status.HTTP_200_OK)
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        task_count = instance.tasks.count()
        # Delete all tasks belonging to this stage before deleting the stage
        if task_count > 0:
            instance.tasks.all().delete()
        self.perform_destroy(instance)
        message = f"Stage deleted successfully."
        if task_count > 0:
            message += f" {task_count} task(s) inside this stage were also deleted."
        return Response({'status': 'success', 'message': message, 'status_code': status.HTTP_200_OK, 'tasks_deleted': task_count}, status=status.HTTP_200_OK)
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='project__branch_id', strict=False)
        return obj

class StageInstanceCompleteStageAPIView(ScopedStageInstanceQuerysetMixin, generics.GenericAPIView):
    serializer_class = StageInstanceSerializer
    queryset = StageInstance.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='project__branch_id', strict=False)
        return obj
    def complete_stage(self, request, pk=None):
        try:
            stage = self.get_object()
            if stage.status in ('completed', 'skipped'):
                return Response({'detail': 'Stage is already completed or skipped.'}, status=400)

            action = str(request.data.get('action') or 'complete').strip().lower()
            if action not in ('complete', 'skip'):
                action = 'complete'
            resolve_pending = bool(request.data.get('resolve_pending'))
            completion_notes = str(request.data.get('completion_notes') or '').strip()

            terminal = [TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.ARCHIVED]
            incomplete = stage.tasks.exclude(status__in=terminal)
            incomplete_mandatory = incomplete.filter(is_mandatory=True)

            # Without an explicit resolve, keep the legacy mandatory-task guard.
            if action == 'complete' and incomplete_mandatory.exists() and not resolve_pending:
                return Response(
                    {
                        'detail': 'Cannot complete stage with pending mandatory tasks.',
                        'pending_tasks': list(incomplete_mandatory.values_list('title', flat=True)),
                    },
                    status=400,
                )

            now = timezone.now()
            if incomplete.exists() and (resolve_pending or action == 'skip'):
                if action == 'skip':
                    incomplete.update(status=TaskStatus.CANCELLED)
                else:
                    incomplete.update(
                        status=TaskStatus.COMPLETED,
                        completion_percentage=100,
                        completed_by=request.user,
                        completion_date=now,
                        completion_notes=completion_notes or 'Completed with stage',
                    )

            if action == 'skip':
                stage.status = StageInstance.StageStatus.SKIPPED
            else:
                stage.status = StageInstance.StageStatus.COMPLETED
                stage.completion_percentage = 100
                stage.completed_by = request.user
                stage.completed_date = now
                if stage.invoice_trigger:
                    try:
                        admins = User.objects.filter(company=stage.company, role=Role.ADMIN)
                        for admin in admins:
                            Notification.objects.create(
                                company=stage.company,
                                recipient=admin,
                                notif_type=NotificationType.INVOICE_TRIGGER,
                                title=f'Invoice Triggered for {stage.project.name}',
                                body=f"Stage '{stage.name}' is complete. Please process invoicing.",
                                object_type='stage',
                                object_id=stage.id,
                            )
                    except Exception:
                        pass

            # Actual End = real completion/skip day; Actual Start when work began (fallback today).
            stage.actual_end_date = now.date()
            if not stage.actual_start_date:
                stage.actual_start_date = now.date()
            if completion_notes:
                stage.completion_notes = completion_notes
            stage.save()
            stage.project.recalculate_progress()
            return Response({
                'status': stage.status,
                'project_progress': float(stage.project.completion_percentage),
            })
        except Exception as e:
            logger.error(f'Error in StageInstanceViewSet.complete_stage: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.complete_stage(request, *args, **kwargs)

class StageInstanceActivityHistoryAPIView(ScopedStageInstanceQuerysetMixin, generics.GenericAPIView):
    serializer_class = StageInstanceSerializer
    queryset = StageInstance.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'projects'
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='project__branch_id', strict=False)
        return obj
    def activity_history(self, request, pk=None):
        try:
            stage = self.get_object()
            entries = AuditEntry.objects.filter(company=request.user.company, object_type='StageInstance', object_id=stage.id).select_related('actor').order_by('-created_at')
            data = [{'id': str(e.id), 'actor': e.actor.full_name if e.actor else 'System', 'action': e.action, 'before_value': e.before_value, 'after_value': e.after_value, 'timestamp': e.created_at.isoformat()} for e in entries]
            return Response(data)
        except Exception as e:
            logger.error(f'Error in StageInstanceViewSet.activity_history: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.activity_history(request, *args, **kwargs)
