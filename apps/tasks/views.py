from rest_framework import generics
import logging

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from zitrflow_backend.validators import validate_unique_name_ignore_space_case
from zitrflow_backend.progress_filter import apply_progress_filter
from zitrflow_backend.csv_params import apply_id_in_filter, apply_text_multi_filter

from .models import Task, Subtask, TaskStatus, TaskChecklist, TaskChecklistItem

from .serializers import (
    TaskListSerializer,
    TaskOptionSerializer,
    TaskSerializer,
    SubtaskListSerializer,
    SubtaskOptionSerializer,
    SubtaskSerializer,
    TaskChecklistListSerializer,
    TaskChecklistSerializer,
    TaskChecklistItemSerializer,
)

from apps.tenancy.permissions import SameTenantPermission, ErpResourcePermission

from apps.tenancy.mixins import BranchScopedMixin

from apps.tenancy.branch_scope import (
    apply_branch_scope,
    default_branch_for_create,
    assert_object_branch_allowed,
)

from apps.projects.access_mixins import (
    SubtaskAccessQuerysetMixin,
    TaskAccessQuerysetMixin,
    TaskRelatedAccessQuerysetMixin,
)
from apps.projects.selectors import (
    scope_tasks_to_user,
    scope_subtasks_to_user,
    user_can_modify_task,
    user_can_modify_subtask,
)
from rest_framework.exceptions import PermissionDenied


def _require_task_modify(user, task):
    if not user_can_modify_task(user, task):
        raise PermissionDenied(
            'You have view-only access to this task. '
            'Only admins, the project owner, the stage owner, or assignees can modify it.'
        )


def _require_subtask_modify(user, subtask):
    if not user_can_modify_subtask(user, subtask):
        raise PermissionDenied(
            'You have view-only access to this subtask. '
            'Only admins, the project/stage owner, parent-task assignees, or the subtask assignee can modify it.'
        )

from apps.time_logs.models import TimeLog, TimeCategory

from apps.product_types.models import ChecklistRepository

from django.db import transaction

from django.utils import timezone

from django.contrib.contenttypes.models import ContentType

logger = logging.getLogger(__name__)

from django.db.models import (
    Q, F, Sum, Count, Avg, OuterRef, Subquery, IntegerField, Prefetch,
    Value, CharField, DateField, DateTimeField, DecimalField,
)
from django.db.models.functions import Coalesce, Cast

import pandas as pd

import datetime

from apps.comments.models import Comment


def _annotate_task_list_counts(qs):
    """Replace per-row COUNT queries with queryset annotations."""
    task_ct = ContentType.objects.get_for_model(Task)
    comments_sq = (
        Comment.objects.filter(content_type=task_ct, object_id=OuterRef('pk'))
        .order_by()
        .values('object_id')
        .annotate(c=Count('id'))
        .values('c')[:1]
    )
    time_logs_sq = (
        TimeLog.objects.filter(content_type=task_ct, object_id=OuterRef('pk'))
        .order_by()
        .values('object_id')
        .annotate(c=Count('id'))
        .values('c')[:1]
    )
    return qs.annotate(
        annotated_comments_count=Coalesce(
            Subquery(comments_sq, output_field=IntegerField()),
            0,
        ),
        annotated_time_logs_count=Coalesce(
            Subquery(time_logs_sq, output_field=IntegerField()),
            0,
        ),
        annotated_checklist_count=Count('checklists', distinct=True),
        annotated_subtask_count=Count('subtasks', distinct=True),
        annotated_incomplete_subtask_count=Count(
            'subtasks',
            filter=~Q(subtasks__status__in=[
                TaskStatus.COMPLETED,
                TaskStatus.CANCELLED,
                TaskStatus.ARCHIVED,
            ]),
            distinct=True,
        ),
    )


class TaskListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    # assignee/project handled manually below so CSV multi-select works (__in).
    filterset_fields = ['stage_instance']

    def get_serializer_class(self):
        # GET list → lean list; POST create still uses full TaskSerializer
        if self.request.method == 'GET':
            return TaskListSerializer
        return TaskSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['include_subtasks'] = self.request.query_params.get('include_subtasks') == 'true'
        return ctx

    def get_queryset(self):
        user = self.request.user
        include_subtasks = self.request.query_params.get('include_subtasks') == 'true'
        qs = Task.objects.filter(company=user.company).select_related(
            'project', 'project__owner', 'stage_instance', 'stage_instance__owner',
            'assignee', 'secondary_assignee', 'reviewer', 'created_by', 'completed_by',
        ).prefetch_related('checklists')
        if include_subtasks:
            qs = qs.prefetch_related(
                Prefetch(
                    'subtasks',
                    queryset=Subtask.objects.select_related('assignee').order_by('created_at'),
                )
            )
        qs = _annotate_task_list_counts(qs)
        # Non-admins: only tasks on projects they own or belong to as team_members.
        qs = scope_tasks_to_user(qs, user)

        search = self.request.query_params.get('search', '').strip()
        if search:
            from django.db.models.functions import Cast
            from django.db.models import CharField
            qs = qs.annotate(
                due_date_str=Cast('due_date', output_field=CharField())
            )
            # Expand common visual homoglyphs in sans-serif fonts (e.g. 'dl' typed for capital 'DI')
            search_terms = [search]
            lowered = search.lower()
            if 'dl' in lowered:
                search_terms.append(lowered.replace('dl', 'di'))
            elif 'di' in lowered:
                search_terms.append(lowered.replace('di', 'dl'))

            search_q = Q()
            for term in search_terms:
                search_q |= (
                    Q(title__icontains=term) |
                    Q(task_code__icontains=term) |
                    Q(project__name__icontains=term) |
                    Q(assignee__full_name__icontains=term) |
                    Q(priority__istartswith=term) |
                    Q(status__istartswith=term) |
                    Q(due_date_str__icontains=term) |
                    Q(subtasks__title__icontains=term) |
                    Q(subtasks__subtask_code__icontains=term)
                )
            qs = qs.filter(search_q).distinct()

        status_filter = self.request.query_params.get('status')
        if status_filter:
            if ',' in status_filter:
                qs = qs.filter(status__in=status_filter.split(','))
            else:
                qs = qs.filter(status=status_filter)
        elif self.request.method == 'GET' and self.request.query_params.get('include_archived') != 'true':
            qs = qs.exclude(status='archived')

        exclude_status = self.request.query_params.get('exclude_status')
        if exclude_status:
            qs = qs.exclude(status__in=[s.strip() for s in exclude_status.split(',') if s.strip()])

        # Stage-scoped lists: unassigned=true → tasks with no stage_instance
        if self.request.query_params.get('unassigned') == 'true':
            qs = qs.filter(stage_instance__isnull=True)
            
        name = self.request.query_params.get('name')
        if name:
            qs = apply_text_multi_filter(qs, 'title', name)

        qs = apply_id_in_filter(qs, 'assignee_id', self.request.query_params.get('assignee'))
        qs = apply_id_in_filter(qs, 'project_id', self.request.query_params.get('project'))
            
        priority = self.request.query_params.get('priority')
        if priority:
            qs = qs.filter(priority__in=priority.split(','))
            
        due_date_after = self.request.query_params.get('due_date_after')
        if due_date_after:
            qs = qs.filter(due_date__gte=due_date_after)
            
        due_date_before = self.request.query_params.get('due_date_before')
        if due_date_before:
            qs = qs.filter(due_date__lte=due_date_before)
            
        qs = apply_progress_filter(qs, self.request.query_params)

        date_filter = self.request.query_params.get('date_filter')
        if date_filter == 'today':
            today = timezone.now().date()
            qs = qs.filter(due_date=today)
        elif date_filter == 'overdue':
            today = timezone.now().date()
            qs = qs.filter(due_date__lt=today).exclude(status__in=['completed', 'cancelled', 'archived'])
        elif date_filter == 'on_time':
            qs = qs.filter(
                status='completed'
            ).filter(
                Q(due_date__isnull=True) | Q(actual_end_date__lte=F('due_date'))
            )
            
        if self.request.query_params.get('created_by_me') == 'true':
            qs = qs.filter(created_by=user)
            
        qs = apply_branch_scope(qs, self.request)
        
        ordering = self.request.query_params.get('ordering')
        if ordering in ('due_date', 'due_date_asc'):
            qs = qs.order_by(F('due_date').asc(nulls_last=True), '-created_at', '-id')
        elif ordering == '-due_date':
            qs = qs.order_by(F('due_date').desc(nulls_last=True), '-created_at', '-id')
        elif ordering in ('created_at', 'created_at_asc'):
            qs = qs.order_by('created_at', 'id')
        elif ordering in ('-created_at', 'created_at_desc'):
            qs = qs.order_by('-created_at', '-id')
        elif ordering:
            qs = qs.order_by(ordering, '-id')
        else:
            qs = qs.order_by('-created_at', '-id')
            
        return qs
    def perform_create(self, serializer):
        try:
            from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
            kwargs = {'company': self.request.user.company}
            project = serializer.validated_data.get('project')
            branch = default_branch_for_create(self.request)
            if branch is None and project is not None and getattr(project, 'branch_id', None):
                branch = project.branch
            if getattr(self.request, 'branch_filtering_enabled', False) and branch is None:
                raise DRFPermissionDenied(
                    'Select an organisation unit before creating records.'
                )
            if branch is not None:
                kwargs['branch'] = branch
            kwargs['created_by'] = self.request.user
            kwargs['last_updated_by'] = self.request.user
            task = serializer.save(**kwargs)
            if task.assignee and task.assignee != self.request.user:
                pass
        except Exception as e:
            logger.error(f'Error in TaskViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        from http.client import responses as HTTP_STATUS_CODES

        # Lightweight KPI aggregate — avoids serializing hundreds of task rows.
        if request.query_params.get('stats_only') == 'true':
            qs = self.filter_queryset(self.get_queryset())
            agg = qs.aggregate(
                total=Count('id'),
                completed=Count(
                    'id',
                    filter=Q(status=TaskStatus.COMPLETED) | Q(completion_percentage=100),
                ),
                estimated_hours=Sum('estimated_hours'),
                actual_hours=Sum('total_actual_hours'),
                avg_completion=Avg('completion_percentage'),
            )
            data = {
                'total': agg['total'] or 0,
                'completed': agg['completed'] or 0,
                'estimated_hours': float(agg['estimated_hours'] or 0),
                'actual_hours': float(agg['actual_hours'] or 0),
                'avg_completion': round(float(agg['avg_completion'] or 0), 1),
            }
            return Response(
                {'data': data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
                status=status.HTTP_200_OK,
            )

        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)


class TaskOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal task rows for dropdowns / pickers."""
    serializer_class = TaskOptionSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission]
    erp_resource = 'tasks'
    pagination_class = None

    def get_queryset(self):
        user = self.request.user
        qs = Task.objects.filter(company=user.company).select_related('project')
        qs = scope_tasks_to_user(qs, user)
        status_filter = self.request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status__in=status_filter.split(',')) if ',' in status_filter else qs.filter(status=status_filter)
        elif self.request.query_params.get('include_archived') != 'true':
            qs = qs.exclude(status='archived')
        project_id = self.request.query_params.get('project')
        if project_id:
            qs = qs.filter(project_id=project_id)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(title__icontains=search) |
                Q(task_code__icontains=search) |
                Q(project__name__icontains=search)
            )
        qs = apply_branch_scope(qs, self.request)
        return qs.only(
            'id',
            'title',
            'task_code',
            'project_id',
            'status',
            'planned_start_date',
            'due_date',
            'company_id',
            'branch_id',
            'created_at',
        ).order_by('-created_at', '-id')

    def list(self, request, *args, **kwargs):
        from http.client import responses as HTTP_STATUS_CODES
        response = super().list(request, *args, **kwargs)
        return Response(
            {
                'data': response.data,
                'status_code': status.HTTP_200_OK,
                'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK],
            },
            status=status.HTTP_200_OK,
        )


class TaskDetailAPIView(TaskAccessQuerysetMixin, BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = Task.objects.select_related(
        'project', 'project__owner', 'stage_instance', 'stage_instance__owner',
        'assignee', 'secondary_assignee',
    ).all()
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    filterset_fields = ['assignee', 'project', 'stage_instance']
    search_fields = ['title', 'task_code']

    def retrieve(self, request, *args, **kwargs):
        # Keep Rework / Total hours in sync with Time Logs (fixes stale 0.00 display)
        instance = self.get_object()
        try:
            from apps.time_logs.signals import sync_task_hours_from_logs
            sync_task_hours_from_logs(instance)
            instance.refresh_from_db()
        except Exception as ex:
            logger.warning(f'Could not sync task hours on retrieve: {ex}')
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    def perform_destroy(self, instance):
        _require_task_modify(self.request.user, instance)
        try:
            if instance.task_type == 'predefined' and instance.stage_instance:
                stage = instance.stage_instance
                deleted_tasks = getattr(stage, 'deleted_predefined_tasks', [])
                if isinstance(deleted_tasks, list):
                    if instance.title not in deleted_tasks:
                        deleted_tasks.append(instance.title)
                        stage.deleted_predefined_tasks = deleted_tasks
                        stage.save(update_fields=['deleted_predefined_tasks'])
            instance.delete()
        except Exception as e:
            logger.error(f'Error in TaskViewSet.perform_destroy: {e}')
            raise e
    def perform_update(self, serializer):
        from apps.activity_log.models import AuditEntry
        user = self.request.user
        _require_task_modify(user, serializer.instance)

        # ── Capture BEFORE state from serializer.instance (pre-save, no extra DB hit) ──
        inst = serializer.instance
        old_assignee           = inst.assignee
        old_secondary_assignee = getattr(inst, 'secondary_assignee', None)
        old_reviewer           = inst.reviewer
        old_status             = inst.status
        old_priority           = inst.priority
        old_title              = inst.title
        old_due_date           = inst.due_date

        # Reschedule counter
        new_due_date = serializer.validated_data.get('due_date', old_due_date)
        if old_due_date and new_due_date and (old_due_date != new_due_date):
            serializer.validated_data['reschedule_count'] = (inst.reschedule_count or 0) + 1

        # Revision counter
        new_status = serializer.validated_data.get('status', old_status)
        if old_status != 'revision_needed' and new_status == 'revision_needed':
            serializer.validated_data['revision_count'] = (inst.revision_count or 0) + 1

        # ── Save ──────────────────────────────────────────────────────────────
        # Tell the post_save signal to skip its coarse AuditEntry: this view
        # will write precise per-field entries via FIELD_DIFFS below.
        serializer.instance._skip_audit_signal = True
        task = serializer.save(last_updated_by=user)

        # Optional reason (e.g. reassignment reason)
        change_reason = self.request.data.get('change_reason') or self.request.data.get('reassignment_reason') or None

        proj_id   = str(task.project_id) if task.project_id else None
        proj_name = task.project.name if task.project_id and task.project else None

        def _name(u):
            if u is None:
                return None
            return getattr(u, 'full_name', None) or str(u)

        FIELD_DIFFS = [
            ('Task Assignee',      _name(old_assignee),           _name(task.assignee),                        'assigned'),
            ('Secondary Assignee', _name(old_secondary_assignee), _name(getattr(task, 'secondary_assignee', None)), 'assigned'),
            ('Reviewer',           _name(old_reviewer),           _name(task.reviewer),                        'assigned'),
            ('Status',             old_status,                    task.status,                                 'status_changed'),
            ('Priority',           old_priority,                  task.priority,                               'updated'),
            ('Title',              old_title,                     task.title,                                  'updated'),
        ]

        new_due_date = getattr(task, 'due_date', old_due_date)
        if old_due_date and new_due_date and str(old_due_date) != str(new_due_date):
            FIELD_DIFFS.append(('Due Date', str(old_due_date), str(new_due_date), 'rescheduled'))

        try:
            for field_label, prev_val, new_val, action_type in FIELD_DIFFS:
                if prev_val != new_val:
                    AuditEntry.objects.create(
                        company             = user.company,
                        actor               = user,
                        action              = action_type,
                        object_type         = 'Task',
                        object_id           = str(task.id),
                        object_repr         = task.title,
                        field_changed       = field_label,
                        previous_value      = prev_val,
                        new_value           = new_val,
                        change_reason       = (task.reschedule_comment if field_label == 'Due Date' else change_reason) if field_label in ('Task Assignee', 'Secondary Assignee', 'Reviewer', 'Due Date') else None,
                        parent_project_id   = proj_id,
                        parent_project_name = proj_name,
                        reschedule_count    = task.reschedule_count if field_label == 'Due Date' else None,
                        revision_count      = task.revision_count if field_label == 'Status' and task.status == 'revision_needed' else None,
                    )
        except Exception as ex:
            logger.error(f'[activity_log] Failed to create task audit entries: {ex}')

        # ── Notify new assignee ───────────────────────────────────────────────
        if task.assignee and task.assignee != old_assignee:
            try:
                from apps.notifications.services import NotificationService
                if task.task_type == Task.TaskType.AD_HOC:
                    NotificationService.notify_adhoc_task_assigned(task)
                else:
                    NotificationService.notify_task_assigned(task)
            except Exception as ex:
                logger.error(f'Error sending task assignment notification: {ex}')

        # ── Notify reviewer if task entered under_review or completed ─────────
        if task.reviewer:
            if (old_status != 'under_review' and task.status == TaskStatus.UNDER_REVIEW) or (not old_reviewer and task.reviewer and task.status == TaskStatus.UNDER_REVIEW):
                try:
                    from apps.reviews.models import Review, ReviewStatus
                    active_review = Review.objects.filter(company=task.company, task=task, status__in=[ReviewStatus.PENDING, ReviewStatus.UNDER_REVIEW]).first()
                    if not active_review:
                        past_reviews_count = Review.objects.filter(company=task.company, task=task).count()
                        Review.objects.create(
                            company=task.company,
                            branch=task.branch or getattr(task.project, 'branch', None),
                            task=task,
                            reviewer=task.reviewer,
                            review_requested_by=user,
                            status=ReviewStatus.UNDER_REVIEW,
                            review_requested_date=timezone.now(),
                            round_number=past_reviews_count + 1
                        )
                    from apps.notifications.services import NotificationService
                    NotificationService.notify_task_routed_reviewer(task)
                except Exception as ex:
                    logger.error(f'Error creating review or notifying reviewer: {ex}')
            elif old_status != 'completed' and task.status == TaskStatus.COMPLETED:
                try:
                    from apps.notifications.services import NotificationService
                    NotificationService.notify_task_completed(task)
                except Exception as ex:
                    logger.error(f'Error notifying task completed: {ex}')

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        from http.client import responses as HTTP_STATUS_CODES
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                from rest_framework import status
                from rest_framework.response import Response
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)

class TaskSaveProgressAPIView(TaskAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = Task.objects.select_related(
        'project', 'project__owner', 'stage_instance', 'stage_instance__owner',
        'assignee', 'secondary_assignee',
    ).all()
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    filterset_fields = ['assignee', 'project', 'stage_instance']
    search_fields = ['title', 'task_code']
    def save_progress(self, request, pk=None):
        from apps.comments.models import Comment
        try:
            task = self.get_object()
            _require_task_modify(request.user, task)
            old_status = task.status
            new_status = request.data.get('status')
            completion_percentage = request.data.get('completion_percentage')
            hours_spent = request.data.get('hours_spent')
            notes = request.data.get('notes', '')
            try:
                resolved_percentage = float(completion_percentage) if completion_percentage not in [None, ''] else float(task.completion_percentage or 0)
            except ValueError:
                return Response({'detail': 'Invalid completion percentage.'}, status=status.HTTP_400_BAD_REQUEST)
            resolved_status = new_status if new_status else task.status
            from apps.users.models import User, Role
            actual_reviewer = task.reviewer

            # ── Minimum progress guard: never allow progress to go backwards ──
            old_pct = float(task.completion_percentage or 0)
            if completion_percentage is not None:
                new_pct = float(completion_percentage)
                if new_pct < old_pct:
                    return Response(
                        {'detail': f'Progress cannot be reduced below the saved value of {old_pct:.0f}%.'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # ── Hours Worked exemption for non-progress statuses ──────────────
            NON_PROGRESS_STATUSES = {'blocked', 'on_hold', 'waiting_for_client', 'revision_needed', 'cancelled'}
            progress_changed = (
                completion_percentage is not None and
                float(completion_percentage) != old_pct
            )
            hours_required = (
                new_status not in NON_PROGRESS_STATUSES
            ) or progress_changed

            if hours_spent not in (None, ''):
                try:
                    if float(hours_spent) < 0:
                        return Response(
                            {'detail': 'Hours cannot be negative.', 'hours_spent': ['Hours cannot be negative.']},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                except (TypeError, ValueError):
                    return Response(
                        {'detail': 'Hours Worked must be a valid number.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            if hours_required and (not hours_spent or float(hours_spent) <= 0):
                return Response(
                    {'detail': 'Hours Worked is required when updating progress or changing to an active status.'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if (new_status == 'completed' or resolved_percentage == 100):
                if actual_reviewer:
                    # Always route through under_review when a reviewer is assigned,
                    # even if the assignee and reviewer are the same person.
                    new_status = 'under_review'
                    resolved_status = 'under_review'
                else:
                    new_status = 'completed'
                    resolved_status = 'completed'
            if resolved_status not in ['completed', 'under_review'] and resolved_percentage == 100:
                return Response({'detail': 'Cannot have 100% completion unless status is Completed or Under Review.'}, status=status.HTTP_400_BAD_REQUEST)
            if resolved_status == 'completed' and resolved_percentage != 100:
                return Response({'detail': 'Status can only be Completed if completion percentage is 100%.'}, status=status.HTTP_400_BAD_REQUEST)
            with transaction.atomic():
                if new_status in ['completed', 'under_review']:
                    incomplete_mandatory = task.checklists.filter(is_mandatory=True, items__is_completed=False).exists()
                    if incomplete_mandatory:
                        return Response({'detail': 'Cannot complete task. Mandatory checklists are incomplete.'}, status=status.HTTP_400_BAD_REQUEST)
                if new_status:
                    if new_status == 'on_hold' and (not request.data.get('on_hold_reason')):
                        return Response({'detail': 'On Hold Reason is required when task is on hold.'}, status=status.HTTP_400_BAD_REQUEST)
                    if new_status == 'blocked' and (not request.data.get('blocked_reason_code')):
                        return Response({'detail': 'Blocked Reason is required when task is blocked.'}, status=status.HTTP_400_BAD_REQUEST)
                    if new_status == 'revision_needed' and (not request.data.get('revision_notes')):
                        return Response({'detail': 'Revision Notes are required when a revision is needed.'}, status=status.HTTP_400_BAD_REQUEST)
                    if new_status == 'cancelled' and (not request.data.get('cancellation_reason')):
                        return Response({'detail': 'Cancellation Reason is required when cancelling.'}, status=status.HTTP_400_BAD_REQUEST)
                    if new_status in ['completed', 'under_review'] and (not request.data.get('completion_notes')):
                        ct = ContentType.objects.get_for_model(Task)
                        has_comments = Comment.objects.filter(content_type=ct, object_id=task.id).exists()
                        has_time_logs = TimeLog.objects.filter(content_type=ct, object_id=task.id).exists()
                        hours_spent = request.data.get('hours_spent')
                        has_current_time_log = bool(hours_spent and float(hours_spent) > 0)
                        if not has_comments and (not has_time_logs) and (not has_current_time_log):
                            return Response({'detail': 'Completion Notes are required because no comments or time logs exist for this task.'}, status=status.HTTP_400_BAD_REQUEST)
                    if new_status == 'waiting_for_client':
                        followup_data = request.data.get('follow_up')
                        if followup_data:
                            from apps.follow_ups.models import FollowUp, FollowUpLinkedType, FollowUpPriority
                            ct = ContentType.objects.get_for_model(Task)
                            FollowUp.objects.create(company=self.request.user.company, title=followup_data.get('title', f'Follow up with client — {task.title}'), description=followup_data.get('description', ''), linked_object_type=FollowUpLinkedType.TASK, content_type=ct, object_id=task.id, assignee_id=followup_data.get('assignee_id') or getattr(getattr(task, 'project', None), 'owner_id', None) or task.assignee_id or self.request.user.id, priority=followup_data.get('priority', FollowUpPriority.HIGH), due_date=followup_data.get('due_date') or (timezone.now() + timezone.timedelta(days=1)).date(), created_by=self.request.user, last_modified_by=self.request.user)
                    task.status = new_status
                    if new_status == 'under_review':
                        task.completion_notes = request.data.get('completion_notes', task.completion_notes)
                        from apps.reviews.models import Review, ReviewStatus
                        past_reviews_count = Review.objects.filter(company=task.company, task=task).count()
                        active_review = Review.objects.filter(company=task.company, task=task, status__in=[ReviewStatus.PENDING, ReviewStatus.UNDER_REVIEW]).first()
                        if active_review:
                            review_obj = active_review
                            review_obj.status = ReviewStatus.UNDER_REVIEW
                            review_obj.notes = notes or request.data.get('completion_notes', '')
                            review_obj.review_requested_date = timezone.now()
                            review_obj.save()
                        else:
                            round_num = past_reviews_count + 1
                            review_obj = Review.objects.create(company=task.company, branch=task.branch or getattr(task.project, 'branch', None), task=task, reviewer=actual_reviewer, review_requested_by=self.request.user, status=ReviewStatus.UNDER_REVIEW, notes=notes or request.data.get('completion_notes', ''), review_requested_date=timezone.now(), round_number=round_num)
                        from apps.notifications.models import Notification, NotificationType
                        Notification.objects.create(company=task.company, recipient=actual_reviewer, notif_type=NotificationType.TASK_COMPLETED, title=f'Task Ready for Review: {task.title}', body=f"Task '{task.title}' was marked complete and submitted for review by {self.request.user.full_name or self.request.user.username}.", object_type='task', object_id=task.id)  # object_type canonical: deep-links to /tasks/view/{id}
                    elif new_status == 'completed':
                        task.completed_by = self.request.user
                        task.completion_date = timezone.now()
                        task.completion_notes = request.data.get('completion_notes', task.completion_notes)
                        # No admin notifications for completed tasks as per requirement
                    elif new_status == 'on_hold':
                        task.on_hold_reason_id = request.data.get('on_hold_reason')
                        task.on_hold_reason_text = request.data.get('on_hold_reason_text', '')
                    elif new_status == 'blocked':
                        task.blocked_reason = request.data.get('blocked_reason')
                        task.blocked_reason_code_id = request.data.get('blocked_reason_code')
                    elif new_status == 'revision_needed':
                        task.revision_notes = request.data.get('revision_notes')
                        task.revision_count += 1
                    elif new_status == 'cancelled':
                        task.cancellation_reason = request.data.get('cancellation_reason')
                        task.cancelled_by = self.request.user
                if completion_percentage is not None:
                    task.completion_percentage = resolved_percentage
                task.last_updated_by = self.request.user
                # The view writes a precise status_changed AuditEntry below;
                # suppress the signal's generic entry to avoid duplicates.
                task._skip_audit_signal = True
                task.save()
                # ── Audit log for status change via save_progress ──────────────
                if new_status and new_status != old_status:
                    try:
                        from apps.activity_log.models import AuditEntry
                        AuditEntry.objects.create(
                            company             = self.request.user.company,
                            actor               = self.request.user,
                            action              = 'status_changed',
                            object_type         = 'Task',
                            object_id           = str(task.id),
                            object_repr         = task.title,
                            field_changed       = 'Status',
                            previous_value      = old_status,
                            new_value           = new_status,
                            change_reason       = (
                                request.data.get('on_hold_reason_text')
                                or request.data.get('revision_notes')
                                or request.data.get('cancellation_reason')
                                or request.data.get('completion_notes')
                                or None
                            ),
                            parent_project_id   = str(task.project_id) if task.project_id else None,
                            parent_project_name = task.project.name if task.project_id and task.project else None,
                            revision_count      = task.revision_count if new_status == 'revision_needed' else None,
                        )
                    except Exception as ex:
                        logger.error(f'[activity_log] Failed to create task status audit entry: {ex}')
                if hours_spent and float(hours_spent) > 0:
                    category = TimeCategory.TASK_TIME
                    if task.status == 'revision_needed' or old_status == 'revision_needed' or getattr(task, 'revision_count', 0) > 0:
                        category = TimeCategory.REVISION_TIME
                    TimeLog.objects.create(company=self.request.user.company, user=self.request.user, content_type=ContentType.objects.get_for_model(Task), object_id=task.id, project=task.project, branch=task.branch or getattr(task.project, 'branch', None), hours_spent=hours_spent, date_of_work=timezone.now().date(), category=category, notes=request.data.get('completion_notes') or notes, task_status_at_log=task.status, stage=task.stage_instance.name if task.stage_instance else None, completion_percentage_at_log=task.completion_percentage, round_number=getattr(task, 'revision_count', 0) + 1)
            task.refresh_from_db()
            return Response({'status': 'progress saved', 'task': TaskSerializer(task).data})
        except Exception as e:
            logger.error(f'Error in TaskViewSet.save_progress: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.save_progress(request, *args, **kwargs)

class TaskAssignChecklistAPIView(TaskAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    filterset_fields = ['assignee', 'project', 'stage_instance']
    search_fields = ['title', 'task_code']
    def assign_checklist(self, request, pk=None):
        try:
            task = self.get_object()
            template_id = request.data.get('template_id')
            is_mandatory = request.data.get('is_mandatory', False)
            if not template_id:
                return Response({'detail': 'template_id is required'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                template_qs = ChecklistRepository.objects.filter(id=template_id, company=self.request.user.company, is_active=True)
                template_qs = apply_branch_scope(template_qs, self.request, strict=True)
                template = template_qs.get()
            except ChecklistRepository.DoesNotExist:
                return Response({'detail': 'Active checklist template not found'}, status=status.HTTP_400_BAD_REQUEST)
            if task.checklists.filter(template=template).exists():
                return Response({'detail': 'This checklist is already assigned to this task'}, status=status.HTTP_400_BAD_REQUEST)
            with transaction.atomic():
                task_checklist = TaskChecklist.objects.create(company=self.request.user.company, task=task, template=template, name=template.name, is_mandatory=is_mandatory)
                for item in template.template_items.all():
                    TaskChecklistItem.objects.create(company=self.request.user.company, task_checklist=task_checklist, content=item.content, order=item.order)
            return Response(TaskSerializer(task).data)
        except Exception as e:
            logger.error(f'Error in TaskViewSet.assign_checklist: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.assign_checklist(request, *args, **kwargs)

class TaskArchiveAPIView(TaskAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    filterset_fields = ['assignee', 'project', 'stage_instance']
    search_fields = ['title', 'task_code']
    def archive(self, request, pk=None):
        try:
            task = self.get_object()
            if task.status == TaskStatus.ARCHIVED:
                return Response({'detail': 'Task is already archived'}, status=status.HTTP_400_BAD_REQUEST)
            task.status = TaskStatus.ARCHIVED
            task.last_updated_by = self.request.user
            # Signal would write a generic 'updated' entry; suppress it and
            # write a precise 'status_changed' entry here instead.
            task._skip_audit_signal = True
            task.save(update_fields=['status', 'updated_at', 'last_updated_by'])
            try:
                from apps.activity_log.models import AuditEntry
                AuditEntry.objects.create(
                    company       = self.request.user.company,
                    actor         = self.request.user,
                    action        = 'status_changed',
                    object_type   = 'Task',
                    object_id     = str(task.id),
                    object_repr   = task.title,
                    field_changed = 'Status',
                    previous_value= task.status if task.status != TaskStatus.ARCHIVED else 'archived',
                    new_value     = TaskStatus.ARCHIVED,
                    parent_project_id   = str(task.project_id) if task.project_id else None,
                    parent_project_name = task.project.name if task.project_id and task.project else None,
                )
            except Exception as ex:
                logger.error(f'[activity_log] Failed to log task archive: {ex}')
            return Response({'status': 'archived', 'task': TaskSerializer(task).data})
        except Exception as e:
            logger.error(f'Error in TaskViewSet.archive: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.archive(request, *args, **kwargs)

class TaskReactivateAPIView(TaskAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    filterset_fields = ['assignee', 'project', 'stage_instance']
    search_fields = ['title', 'task_code']
    def reactivate(self, request, pk=None):
        try:
            task = self.get_object()
            if task.status != TaskStatus.ARCHIVED:
                return Response({'detail': 'Task is not archived'}, status=status.HTTP_400_BAD_REQUEST)
            task.status = TaskStatus.CREATED
            task.last_updated_by = self.request.user
            # Suppress signal generic entry; write precise audit entry below.
            task._skip_audit_signal = True
            task.save(update_fields=['status', 'updated_at', 'last_updated_by'])
            try:
                from apps.activity_log.models import AuditEntry
                AuditEntry.objects.create(
                    company       = self.request.user.company,
                    actor         = self.request.user,
                    action        = 'status_changed',
                    object_type   = 'Task',
                    object_id     = str(task.id),
                    object_repr   = task.title,
                    field_changed = 'Status',
                    previous_value= TaskStatus.ARCHIVED,
                    new_value     = TaskStatus.CREATED,
                    parent_project_id   = str(task.project_id) if task.project_id else None,
                    parent_project_name = task.project.name if task.project_id and task.project else None,
                )
            except Exception as ex:
                logger.error(f'[activity_log] Failed to log task reactivate: {ex}')
            return Response({'status': 'reactivated', 'task': TaskSerializer(task).data})
        except Exception as e:
            logger.error(f'Error in TaskViewSet.reactivate: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reactivate(request, *args, **kwargs)

class TaskBulkUploadAPIView(BranchScopedMixin, generics.GenericAPIView):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    filterset_fields = ['assignee', 'project', 'stage_instance']
    search_fields = ['title', 'task_code']
    REQUIRED_TASK_COLUMNS = [
        'Title', 'Project Code', 'Assignee Email', 'Task Type',
        'Stage Name', 'Priority', 'Estimated Hours',
    ]

    def bulk_upload(self, request):
        from zitrflow_backend.bulk_upload import (
            bulk_error_response,
            cell_str,
            format_validation_error,
            missing_required_columns,
            parse_optional_date,
            read_upload_dataframe,
        )
        from apps.projects.models import Project, StageInstance
        from apps.users.models import User
        from apps.activity_log.models import AuditEntry

        if 'file' not in request.FILES:
            return Response({'detail': 'No file uploaded.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            df = read_upload_dataframe(request.FILES['file'])
        except ValueError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'Error reading file in Task bulk_upload: {e}')
            return Response(
                {'detail': f'Error reading file: {str(e)}. Use "Download Sample CSV" for the correct template.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        missing = missing_required_columns(df, self.REQUIRED_TASK_COLUMNS)
        if missing:
            return Response(
                {
                    'detail': (
                        f'Missing required columns: {", ".join(missing)}. '
                        f'Expected columns: {", ".join(self.REQUIRED_TASK_COLUMNS)}.'
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if df.empty:
            return Response({'detail': 'The uploaded file has no data rows.'}, status=status.HTTP_400_BAD_REQUEST)

        company = request.user.company
        errors = []
        prepared_rows = []
        seen_titles = set()
        project_cache = {}
        assignee_cache = {}
        stage_cache = {}
        priority_map = {'low': 'low', 'medium': 'medium', 'high': 'high', 'critical': 'critical'}

        for index, row in df.iterrows():
            row_num = int(index) + 2
            title = cell_str(row, 'Title')
            project_code = cell_str(row, 'Project Code')
            assignee_email = cell_str(row, 'Assignee Email')
            task_type = cell_str(row, 'Task Type').lower() or 'ad_hoc'
            stage_name = cell_str(row, 'Stage Name')
            priority = cell_str(row, 'Priority').lower() or 'medium'
            est_hours_raw = row.get('Estimated Hours') if hasattr(row, 'get') else None

            if not title:
                errors.append(f'Row {row_num}: Title is required.')
                continue

            title_key = title.replace(' ', '').lower()
            if title_key in seen_titles:
                errors.append(f"Row {row_num}: Title '{title}' is duplicated in this file.")
                continue
            seen_titles.add(title_key)

            try:
                validate_unique_name_ignore_space_case(
                    Task, 'title', title, None, company,
                    error_message='A Task with this title already exists.',
                )
            except ValidationError as e:
                errors.append(f"Row {row_num}: Title '{title}' — {format_validation_error(e)}")
                continue

            if not project_code:
                errors.append(f'Row {row_num}: Project Code is required.')
                continue
            if not assignee_email:
                errors.append(f'Row {row_num}: Assignee Email is required.')
                continue
            if task_type not in ('ad_hoc', 'predefined'):
                task_type = 'ad_hoc'

            from django.utils import timezone as dj_tz

            try:
                planned_start_date = parse_optional_date(row, 'Planned Start Date', 'Start Date')
                due_date = parse_optional_date(row, 'Due Date', 'Planned End Date', 'End Date')
            except ValueError as de:
                errors.append(f'Row {row_num}: {de}')
                continue

            code_key = project_code.lower()
            if code_key not in project_cache:
                try:
                    project_cache[code_key] = Project.objects.get(company=company, code__iexact=project_code)
                except Project.DoesNotExist:
                    project_cache[code_key] = None
                except Project.MultipleObjectsReturned:
                    errors.append(f"Row {row_num}: Project Code '{project_code}' matches multiple projects.")
                    continue
            project = project_cache[code_key]
            if project is None:
                errors.append(f"Row {row_num}: Project with code '{project_code}' not found.")
                continue

            # Default missing task dates from the parent project (or today).
            today = dj_tz.now().date()
            if not planned_start_date:
                planned_start_date = project.planned_start_date or (
                    project.created_at.date() if getattr(project, 'created_at', None) else today
                )
            if not due_date:
                due_date = project.planned_end_date or planned_start_date
            if due_date < planned_start_date:
                errors.append(f'Row {row_num}: Due Date cannot be before Planned Start Date.')
                continue

            email_key = assignee_email.lower()
            if email_key not in assignee_cache:
                try:
                    assignee_cache[email_key] = User.objects.get(
                        company=company, email__iexact=assignee_email, is_active=True
                    )
                except User.DoesNotExist:
                    assignee_cache[email_key] = None
                except User.MultipleObjectsReturned:
                    errors.append(f"Row {row_num}: Assignee Email '{assignee_email}' matches multiple users.")
                    continue
            assignee = assignee_cache[email_key]
            if assignee is None:
                errors.append(f"Row {row_num}: Active user with email '{assignee_email}' not found.")
                continue

            stage_instance = None
            if project.work_model == 'workflow_based':
                if task_type == 'predefined' and not stage_name:
                    errors.append(
                        f'Row {row_num}: Stage Name is required for predefined tasks in workflow projects.'
                    )
                    continue
                if stage_name:
                    stage_key = (project.id, stage_name.lower())
                    if stage_key not in stage_cache:
                        try:
                            stage_cache[stage_key] = StageInstance.objects.get(
                                company=company, project=project, name__iexact=stage_name
                            )
                        except StageInstance.DoesNotExist:
                            stage_cache[stage_key] = None
                        except StageInstance.MultipleObjectsReturned:
                            errors.append(
                                f"Row {row_num}: Stage '{stage_name}' matches multiple stages "
                                f"in project '{project_code}'."
                            )
                            continue
                    stage_instance = stage_cache[stage_key]
                    if stage_instance is None:
                        errors.append(
                            f"Row {row_num}: Stage '{stage_name}' not found in project '{project_code}'."
                        )
                        continue

            try:
                if est_hours_raw is None or (isinstance(est_hours_raw, float) and pd.isna(est_hours_raw)):
                    est_hours_val = None
                else:
                    text = str(est_hours_raw).strip()
                    est_hours_val = float(text) if text and text.lower() not in ('none', 'nan') else None
            except (ValueError, TypeError):
                errors.append(f'Row {row_num}: Invalid Estimated Hours.')
                continue

            prepared_rows.append({
                'row_num': row_num,
                'title': title,
                'project': project,
                'assignee': assignee,
                'task_type': task_type,
                'planned_start_date': planned_start_date,
                'due_date': due_date,
                'stage_instance': stage_instance,
                'mapped_priority': priority_map.get(priority, 'medium'),
                'est_hours_val': est_hours_val,
            })

        if errors:
            return bulk_error_response(errors)

        success_count = 0
        try:
            with transaction.atomic():
                for item in prepared_rows:
                    row_num = item['row_num']
                    try:
                        task = Task.objects.create(
                            company=company,
                            project=item['project'],
                            title=item['title'],
                            task_type=item['task_type'],
                            assignee=item['assignee'],
                            planned_start_date=item['planned_start_date'],
                            due_date=item['due_date'],
                            stage_instance=item['stage_instance'],
                            priority=item['mapped_priority'],
                            estimated_hours=item['est_hours_val'],
                            created_by=request.user,
                            last_updated_by=request.user,
                            branch=item['project'].branch,
                        )
                        AuditEntry.objects.create(
                            company=company,
                            actor=request.user,
                            action='created',
                            object_type='Task',
                            object_id=task.id,
                            object_repr=str(task),
                            after_value={'title': item['title'], 'status': 'created', 'via': 'bulk_upload'},
                        )
                        success_count += 1
                    except Exception as ex:
                        logger.exception(f'Task bulk_upload create failed at row {row_num}')
                        raise ValidationError(
                            f"Row {row_num}: Could not create task '{item['title']}' — {str(ex)}"
                        )
        except ValidationError as e:
            return bulk_error_response([format_validation_error(e)])
        except Exception as e:
            logger.exception('Error in Task bulk_upload create phase')
            return Response(
                {
                    'detail': 'Import failed while saving tasks.',
                    'errors': [f'Unexpected error during save: {str(e)}'],
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {'detail': f'Successfully imported {success_count} tasks.'},
            status=status.HTTP_201_CREATED,
        )
    def post(self, request, *args, **kwargs):
        return self.bulk_upload(request, *args, **kwargs)


class SubtaskListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    queryset = Subtask.objects.all()
    serializer_class = SubtaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'subtasks'

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return SubtaskListSerializer
        return SubtaskSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['include_recurrence'] = self.request.query_params.get('include_recurrence') == 'true'
        return ctx

    def get_queryset(self):
        user = self.request.user
        qs = Subtask.objects.filter(company=user.company).select_related(
            'task', 'task__project', 'task__stage_instance', 'assignee', 'created_by', 'completed_by',
        )
        if self.request.query_params.get('include_recurrence') == 'true':
            qs = qs.select_related('recurrence_rule')
        qs = scope_subtasks_to_user(qs, user)

        search = self.request.query_params.get('search', '').strip()
        if search:
            from django.db.models.functions import Cast
            from django.db.models import CharField
            qs = qs.annotate(
                due_date_str=Cast('due_date', output_field=CharField())
            ).filter(
                Q(title__icontains=search) |
                Q(subtask_code__icontains=search) |
                Q(assignee__full_name__icontains=search) |
                Q(priority__icontains=search) |
                Q(status__icontains=search) |
                Q(due_date_str__icontains=search)
            )
            
        status_filter = self.request.query_params.get('status')
        if status_filter:
            if ',' in status_filter:
                qs = qs.filter(status__in=status_filter.split(','))
            else:
                qs = qs.filter(status=status_filter)
        elif self.request.method == 'GET' and self.request.query_params.get('include_archived') != 'true':
            qs = qs.exclude(status='archived')

        exclude_status = self.request.query_params.get('exclude_status')
        if exclude_status:
            qs = qs.exclude(status__in=[s.strip() for s in exclude_status.split(',') if s.strip()])
            
        subtask_code = self.request.query_params.get('subtask_code')
        if subtask_code:
            qs = apply_text_multi_filter(qs, 'subtask_code', subtask_code)
            
        name = self.request.query_params.get('name')
        if name:
            qs = apply_text_multi_filter(qs, 'title', name)
            
        qs = apply_id_in_filter(qs, 'assignee_id', self.request.query_params.get('assignee'))

        exclude_assignee = self.request.query_params.get('exclude_assignee')
        if exclude_assignee:
            qs = qs.exclude(assignee_id=exclude_assignee)

        # Scope to a project's tasks (avoids fetching every company subtask client-side)
        qs = apply_id_in_filter(qs, 'task__project_id', self.request.query_params.get('project'))
        qs = apply_id_in_filter(qs, 'task_id', self.request.query_params.get('task'))
            
        priority = self.request.query_params.get('priority')
        if priority:
            qs = qs.filter(priority__in=priority.split(','))
            
        due_date_after = self.request.query_params.get('due_date_after')
        if due_date_after:
            qs = qs.filter(due_date__gte=due_date_after)
            
        due_date_before = self.request.query_params.get('due_date_before')
        if due_date_before:
            qs = qs.filter(due_date__lte=due_date_before)
            
        qs = apply_progress_filter(qs, self.request.query_params)

        date_filter = self.request.query_params.get('date_filter')
        if date_filter == 'today':
            today = timezone.now().date()
            qs = qs.filter(due_date=today)
        elif date_filter == 'overdue':
            today = timezone.now().date()
            qs = qs.filter(due_date__lt=today).exclude(status__in=['completed', 'cancelled', 'archived'])
            
        qs = apply_branch_scope(qs, self.request)
        
        ordering = self.request.query_params.get('ordering')
        if ordering in ('due_date', 'due_date_asc'):
            qs = qs.order_by(F('due_date').asc(nulls_last=True), '-created_at', '-id')
        elif ordering == '-due_date':
            qs = qs.order_by(F('due_date').desc(nulls_last=True), '-created_at', '-id')
        elif ordering in ('created_at', 'created_at_asc'):
            qs = qs.order_by('created_at', 'id')
        elif ordering in ('-created_at', 'created_at_desc'):
            qs = qs.order_by('-created_at', '-id')
        elif ordering:
            qs = qs.order_by(ordering, '-id')
        else:
            qs = qs.order_by('-created_at', '-id')
            
        return qs
    def perform_create(self, serializer):
        try:
            task = serializer.validated_data.get('task')
            if task is not None:
                _require_task_modify(self.request.user, task)
            kwargs = {'company': self.request.user.company}
            branch = default_branch_for_create(self.request)
            if branch is None and task is not None and getattr(task, 'branch_id', None):
                branch = task.branch
            if getattr(self.request, 'branch_filtering_enabled', False) and branch is None:
                raise PermissionDenied(
                    'Select an organisation unit before creating records.'
                )
            if branch is not None:
                kwargs['branch'] = branch
            kwargs['created_by'] = self.request.user
            kwargs['last_updated_by'] = self.request.user
            serializer.save(**kwargs)
        except PermissionDenied:
            raise
        except Exception as e:
            logger.error(f'Error in SubtaskViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        from http.client import responses as HTTP_STATUS_CODES
        from rest_framework import status
        from rest_framework.response import Response

        # Lightweight KPI aggregate — avoids serializing every subtask row.
        if request.query_params.get('stats_only') == 'true':
            qs = self.filter_queryset(self.get_queryset())
            agg = qs.aggregate(
                total=Count('id'),
                completed=Count(
                    'id',
                    filter=Q(status=TaskStatus.COMPLETED) | Q(completion_percentage=100),
                ),
                estimated_hours=Sum('estimated_hours'),
                actual_hours=Sum('total_actual_hours'),
            )
            data = {
                'total': agg['total'] or 0,
                'completed': agg['completed'] or 0,
                'estimated_hours': float(agg['estimated_hours'] or 0),
                'actual_hours': float(agg['actual_hours'] or 0),
            }
            return Response(
                {'data': data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
                status=status.HTTP_200_OK,
            )

        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)


class SubtaskOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal subtask rows for dropdowns / pickers."""
    serializer_class = SubtaskOptionSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission]
    erp_resource = 'subtasks'
    pagination_class = None

    def get_queryset(self):
        user = self.request.user
        qs = Subtask.objects.filter(company=user.company).select_related('task', 'task__project')
        qs = scope_subtasks_to_user(qs, user)
        if self.request.query_params.get('include_archived') != 'true':
            qs = qs.exclude(status='archived')
        project_id = self.request.query_params.get('project')
        if project_id:
            qs = qs.filter(task__project_id=project_id)
        task_id = self.request.query_params.get('task')
        if task_id:
            qs = qs.filter(task_id=task_id)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(title__icontains=search) |
                Q(subtask_code__icontains=search) |
                Q(task__title__icontains=search)
            )
        qs = apply_branch_scope(qs, self.request)
        return qs.order_by('-created_at', '-id')

    def list(self, request, *args, **kwargs):
        from http.client import responses as HTTP_STATUS_CODES
        response = super().list(request, *args, **kwargs)
        return Response(
            {
                'data': response.data,
                'status_code': status.HTTP_200_OK,
                'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK],
            },
            status=status.HTTP_200_OK,
        )


class SubtaskDetailAPIView(SubtaskAccessQuerysetMixin, BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = Subtask.objects.select_related(
        'task', 'task__project', 'task__project__owner',
        'task__stage_instance', 'task__stage_instance__owner',
        'assignee',
    ).all()
    serializer_class = SubtaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'subtasks'
    def perform_update(self, serializer):
        from apps.activity_log.models import AuditEntry
        instance = self.get_object()
        user = self.request.user
        _require_subtask_modify(user, instance)

        # ── Capture BEFORE state ───────────────────────────────────────────────
        old_assignee  = instance.assignee
        old_status    = instance.status
        old_priority  = instance.priority
        old_title     = instance.title
        old_due_date  = instance.due_date

        # Reschedule counter
        new_due_date = serializer.validated_data.get('due_date', old_due_date)
        if old_due_date and new_due_date and old_due_date != new_due_date:
            serializer.validated_data['reschedule_count'] = (instance.reschedule_count or 0) + 1

        # Tell the post_save signal to skip its generic AuditEntry;
        # this view writes precise per-field entries via FIELD_DIFFS below.
        # Assignment notifications still fire from the signal (old assignee tracked in pre_save).
        serializer.instance._skip_audit_signal = True
        subtask = serializer.save(last_updated_by=user)

        change_reason = self.request.data.get('change_reason') or self.request.data.get('reassignment_reason') or None
        proj_id   = str(subtask.task.project_id) if subtask.task_id and subtask.task.project_id else None
        proj_name = subtask.task.project.name if proj_id else None

        def _user_name(u):
            if u is None:
                return None
            return getattr(u, 'full_name', None) or str(u)

        FIELD_DIFFS = [
            ('Task Assignee', _user_name(old_assignee), _user_name(subtask.assignee), 'assigned'),
            ('Status',        old_status,                subtask.status,               'status_changed'),
            ('Priority',      old_priority,              subtask.priority,             'updated'),
            ('Title',         old_title,                 subtask.title,                'updated'),
        ]

        new_due_date = getattr(subtask, 'due_date', old_due_date)
        if old_due_date and new_due_date and str(old_due_date) != str(new_due_date):
            FIELD_DIFFS.append(('Due Date', str(old_due_date), str(new_due_date), 'rescheduled'))

        for field_label, prev_val, new_val, action_type in FIELD_DIFFS:
            if prev_val != new_val:
                AuditEntry.objects.create(
                    company             = user.company,
                    actor               = user,
                    action              = action_type,
                    object_type         = 'Subtask',
                    object_id           = str(subtask.id),
                    object_repr         = subtask.title,
                    field_changed       = field_label,
                    previous_value      = prev_val,
                    new_value           = new_val,
                    change_reason       = (subtask.reschedule_comment if field_label == 'Due Date' else change_reason) if field_label in ('Task Assignee', 'Due Date') else None,
                    parent_project_id   = proj_id,
                    parent_project_name = proj_name,
                    reschedule_count    = subtask.reschedule_count if field_label == 'Due Date' else None,
                )

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        from http.client import responses as HTTP_STATUS_CODES
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                from rest_framework import status
                from rest_framework.response import Response
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)

class SubtaskSaveProgressAPIView(SubtaskAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = Subtask.objects.select_related(
        'task', 'task__project', 'task__project__owner',
        'task__stage_instance', 'task__stage_instance__owner',
        'assignee',
    ).all()
    serializer_class = SubtaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'subtasks'
    def save_progress(self, request, pk=None):
        try:
            subtask = self.get_object()
            _require_subtask_modify(request.user, subtask)
            new_status = request.data.get('status')
            completion_percentage = request.data.get('completion_percentage')
            hours_spent = request.data.get('hours_spent')
            notes = request.data.get('notes', '')
            try:
                resolved_percentage = float(completion_percentage) if completion_percentage not in [None, ''] else float(subtask.completion_percentage or 0)
            except ValueError:
                return Response({'detail': 'Invalid completion percentage.'}, status=status.HTTP_400_BAD_REQUEST)
            resolved_status = new_status if new_status else subtask.status

            # ── Minimum progress guard: never allow progress to go backwards ──
            old_pct = float(subtask.completion_percentage or 0)
            if completion_percentage is not None:
                new_pct = float(completion_percentage)
                if new_pct < old_pct:
                    return Response(
                        {'detail': f'Progress cannot be reduced below the saved value of {old_pct:.0f}%.'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # ── Hours Worked exemption for non-progress statuses ──────────────
            NON_PROGRESS_STATUSES = {'blocked', 'on_hold', 'waiting_for_client', 'revision_needed', 'cancelled'}
            progress_changed = (
                completion_percentage is not None and
                float(completion_percentage) != old_pct
            )
            hours_required = (
                new_status not in NON_PROGRESS_STATUSES
            ) or progress_changed

            if hours_spent not in (None, ''):
                try:
                    if float(hours_spent) < 0:
                        return Response(
                            {'detail': 'Hours cannot be negative.', 'hours_spent': ['Hours cannot be negative.']},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                except (TypeError, ValueError):
                    return Response(
                        {'detail': 'Hours Worked must be a valid number.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            if hours_required and (not hours_spent or float(hours_spent) <= 0):
                return Response(
                    {'detail': 'Hours Worked is required when updating progress or changing to an active status.'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if resolved_status not in ['completed', 'under_review'] and resolved_percentage == 100:
                return Response({'detail': 'Cannot have 100% completion unless status is Completed or Under Review.'}, status=status.HTTP_400_BAD_REQUEST)
            if resolved_status == 'completed' and resolved_percentage != 100:
                return Response({'detail': 'Status can only be Completed if completion percentage is 100%.'}, status=status.HTTP_400_BAD_REQUEST)
            old_status = subtask.status
            with transaction.atomic():
                if new_status:
                    if new_status == 'on_hold' and (not request.data.get('on_hold_reason')):
                        return Response({'detail': 'On Hold Reason is required when subtask is on hold.'}, status=status.HTTP_400_BAD_REQUEST)
                    if new_status == 'blocked' and (not request.data.get('blocked_reason_code')):
                        return Response({'detail': 'Blocked Reason is required when subtask is blocked.'}, status=status.HTTP_400_BAD_REQUEST)
                    if new_status == 'cancelled' and (not request.data.get('cancellation_reason')):
                        return Response({'detail': 'Cancellation Reason is required when cancelling.'}, status=status.HTTP_400_BAD_REQUEST)
                    subtask.status = new_status
                    if new_status == 'completed':
                        subtask.completed_by = self.request.user
                        subtask.completion_date = timezone.now()
                    elif new_status == 'on_hold':
                        subtask.on_hold_reason_id = request.data.get('on_hold_reason')
                        subtask.on_hold_reason_text = request.data.get('on_hold_reason_text', '')
                    elif new_status == 'blocked':
                        subtask.blocked_reason = request.data.get('blocked_reason')
                        subtask.blocked_reason_code_id = request.data.get('blocked_reason_code')
                    elif new_status == 'cancelled':
                        subtask.cancellation_reason = request.data.get('cancellation_reason')
                    if new_status == 'waiting_for_client':
                        from apps.follow_ups.models import FollowUp, FollowUpLinkedType
                        has_pending = FollowUp.objects.filter(content_type=ContentType.objects.get_for_model(Subtask), object_id=subtask.id, status='pending').exists()
                        if not has_pending:
                            FollowUp.objects.create(company=self.request.user.company, title=f'Follow-up for Subtask: {subtask.title}', linked_object_type=FollowUpLinkedType.SUBTASK, content_type=ContentType.objects.get_for_model(Subtask), object_id=subtask.id, assignee=self.request.user, created_by=self.request.user, due_date=timezone.now().date())
                if completion_percentage is not None:
                    subtask.completion_percentage = resolved_percentage
                subtask.last_updated_by = self.request.user
                # Suppress signal's generic 'updated' entry; the signal
                # will still send status-transition notifications.
                subtask._skip_audit_signal = True
                subtask.save()
                if hours_spent and float(hours_spent) > 0:
                    from apps.tasks.models import TERMINAL_STATUSES
                    if old_status in TERMINAL_STATUSES:
                        return Response({'detail': 'Cannot log time on a completed or cancelled subtask.'}, status=status.HTTP_400_BAD_REQUEST)
                    TimeLog.objects.create(company=self.request.user.company, user=self.request.user, content_type=ContentType.objects.get_for_model(Subtask), object_id=subtask.id, project=subtask.task.project if hasattr(subtask, 'task') and subtask.task else None, branch=subtask.branch or getattr(getattr(subtask, 'task', None), 'branch', None), hours_spent=hours_spent, date_of_work=timezone.now().date(), category=TimeCategory.SUBTASK_TIME, notes=notes, task_status_at_log=subtask.status, stage=subtask.task.stage_instance.name if hasattr(subtask, 'task') and subtask.task and hasattr(subtask.task, 'stage_instance') and subtask.task.stage_instance else None, completion_percentage_at_log=subtask.completion_percentage)
            subtask.refresh_from_db()
            return Response({'status': 'progress saved', 'subtask': SubtaskSerializer(subtask).data})
        except Exception as e:
            logger.error(f'Error in SubtaskViewSet.save_progress: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.save_progress(request, *args, **kwargs)

class SubtaskArchiveAPIView(SubtaskAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = Subtask.objects.all()
    serializer_class = SubtaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'subtasks'
    def archive(self, request, pk=None):
        try:
            subtask = self.get_object()
            if subtask.status == TaskStatus.ARCHIVED:
                return Response({'detail': 'Subtask is already archived'}, status=status.HTTP_400_BAD_REQUEST)
            subtask.status = TaskStatus.ARCHIVED
            subtask.last_updated_by = self.request.user
            subtask._skip_audit_signal = True
            subtask.save(update_fields=['status', 'updated_at', 'last_updated_by'])
            return Response({'status': 'archived', 'subtask': SubtaskSerializer(subtask).data})
        except Exception as e:
            logger.error(f'Error in SubtaskViewSet.archive: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.archive(request, *args, **kwargs)

class SubtaskReactivateAPIView(SubtaskAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = Subtask.objects.all()
    serializer_class = SubtaskSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'subtasks'
    def reactivate(self, request, pk=None):
        try:
            subtask = self.get_object()
            if subtask.status != TaskStatus.ARCHIVED:
                return Response({'detail': 'Subtask is not archived'}, status=status.HTTP_400_BAD_REQUEST)
            subtask.status = TaskStatus.CREATED
            subtask.last_updated_by = self.request.user
            subtask._skip_audit_signal = True
            subtask.save(update_fields=['status', 'updated_at', 'last_updated_by'])
            return Response({'status': 'reactivated', 'subtask': SubtaskSerializer(subtask).data})
        except Exception as e:
            logger.error(f'Error in SubtaskViewSet.reactivate: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reactivate(request, *args, **kwargs)


class TaskChecklistListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    queryset = TaskChecklist.objects.all()
    serializer_class = TaskChecklistSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return TaskChecklistListSerializer
        return TaskChecklistSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['include_items'] = self.request.query_params.get('include_items') == 'true'
        return ctx

    def get_queryset(self):
        user = self.request.user
        qs = TaskChecklist.objects.filter(company=user.company)
        if self.request.method == 'GET' and self.request.query_params.get('include_items') == 'true':
            qs = qs.prefetch_related('items')
        task_qs = scope_tasks_to_user(Task.objects.filter(company=user.company), user)
        qs = qs.filter(task__in=task_qs).distinct()
        return apply_branch_scope(qs, self.request, field='task__branch_id', strict=False)
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        from http.client import responses as HTTP_STATUS_CODES
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='task__branch_id', strict=False)
        return obj

class TaskChecklistDetailAPIView(TaskRelatedAccessQuerysetMixin, BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = TaskChecklist.objects.all()
    serializer_class = TaskChecklistSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    related_task_lookup = 'task'
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        from http.client import responses as HTTP_STATUS_CODES
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                from rest_framework import status
                from rest_framework.response import Response
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='task__branch_id', strict=False)
        return obj



class TaskChecklistItemListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    queryset = TaskChecklistItem.objects.all()
    serializer_class = TaskChecklistItemSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    def get_queryset(self):
        user = self.request.user
        qs = TaskChecklistItem.objects.filter(company=user.company)
        task_qs = scope_tasks_to_user(Task.objects.filter(company=user.company), user)
        qs = qs.filter(task_checklist__task__in=task_qs).distinct()
        return apply_branch_scope(qs, self.request, field='task_checklist__task__branch_id', strict=False)
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        from http.client import responses as HTTP_STATUS_CODES
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='task_checklist__task__branch_id', strict=False)
        return obj

class TaskChecklistItemDetailAPIView(TaskRelatedAccessQuerysetMixin, BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = TaskChecklistItem.objects.all()
    related_task_lookup = 'task_checklist__task'
    serializer_class = TaskChecklistItemSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        from http.client import responses as HTTP_STATUS_CODES
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                from rest_framework import status
                from rest_framework.response import Response
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            from rest_framework import status
            from rest_framework.response import Response
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        from rest_framework import status
        from rest_framework.response import Response
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='task_checklist__task__branch_id', strict=False)
        return obj

class TaskChecklistItemToggleCompletionAPIView(TaskRelatedAccessQuerysetMixin, BranchScopedMixin, generics.GenericAPIView):
    queryset = TaskChecklistItem.objects.all()
    related_task_lookup = 'task_checklist__task'
    serializer_class = TaskChecklistItemSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    def get_object(self):
        obj = super().get_object()
        assert_object_branch_allowed(obj, self.request, field='task_checklist__task__branch_id', strict=False)
        return obj
    def toggle_completion(self, request, pk=None):
        try:
            item = self.get_object()
            is_completed = request.data.get('is_completed', True)
            item.is_completed = is_completed
            if is_completed:
                item.completed_by = request.user
                item.completed_at = timezone.now()
            else:
                item.completed_by = None
                item.completed_at = None
            item.save()
            return Response(TaskChecklistItemSerializer(item).data)
        except Exception as e:
            logger.error(f'Error in TaskChecklistItemViewSet.toggle_completion: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.toggle_completion(request, *args, **kwargs)


class RecurringTaskSpawnAPIView(generics.GenericAPIView):
    """
    Admin/developer endpoint to manually trigger the recurring-task
    daily spawn job.  Useful for testing without waiting for midnight.

    POST /api/tasks/v1/trigger-recurring-spawn/
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        # Only superusers or admins may trigger this manually
        user = request.user
        if not (getattr(user, 'is_superuser', False) or getattr(user, 'role', '') in ('admin', 'ceo', 'manager')):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        try:
            from apps.tasks.tasks import spawn_due_recurring_tasks
            result = spawn_due_recurring_tasks.apply()
            return Response({
                'detail': 'Recurring task spawn completed.',
                'result': result.result,
            }, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f'[RecurringTaskSpawn] Manual trigger failed: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class MyWorkListAPIView(BranchScopedMixin, generics.ListAPIView):
    """
    Unified assignee feed (tasks + subtasks) for the Employee Dashboard My Tasks card.

    Query params:
      assignee              — UUID (defaults to request.user)
      page / page_size      — pagination (default page_size=15, max 50)
      date_filter           — today | overdue  (with date_from/date_to: due-in-range / overdue-in-range)
      as_of                 — YYYY-MM-DD reference day (default: today; legacy single-day)
      date_from / date_to   — YYYY-MM-DD strict dashboard range
      created_on_or_before  — YYYY-MM-DD (legacy dashboard as-of)
      priority              — comma-separated priorities
      upcoming              — if true, due_date >= as_of (or >= date_to when ranged), order by due_date asc
    """
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'tasks'
    pagination_class = None

    _EXCLUDED = (TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.ARCHIVED)

    def _parse_as_of(self, request):
        raw = (request.query_params.get('as_of') or '').strip()
        if raw:
            try:
                return datetime.date.fromisoformat(raw)
            except ValueError:
                pass
        return timezone.now().date()

    def _parse_date_range(self, request):
        raw_from = (request.query_params.get('date_from') or '').strip()
        raw_to = (request.query_params.get('date_to') or '').strip()
        date_from = date_to = None
        try:
            if raw_from:
                date_from = datetime.date.fromisoformat(raw_from)
            if raw_to:
                date_to = datetime.date.fromisoformat(raw_to)
        except ValueError:
            return None, None
        if date_from and date_to and date_from > date_to:
            date_from, date_to = date_to, date_from
        if date_from and date_to:
            return date_from, date_to
        return None, None

    def _base_filters(self, qs, request, as_of):
        qs = qs.exclude(status__in=self._EXCLUDED)

        date_filter = (request.query_params.get('date_filter') or '').strip()
        upcoming = request.query_params.get('upcoming') in ('1', 'true', 'True')
        date_from, date_to = self._parse_date_range(request)
        has_range = date_from is not None and date_to is not None
        live_today = timezone.now().date()

        if upcoming:
            floor = date_to if has_range else as_of
            qs = qs.filter(due_date__isnull=False, due_date__gte=floor)
        elif has_range and date_filter == 'today':
            # Due within selected custom range
            qs = qs.filter(due_date__isnull=False, due_date__gte=date_from, due_date__lte=date_to)
        elif has_range and date_filter == 'overdue':
            # Due in range and already past live today
            qs = qs.filter(
                due_date__isnull=False,
                due_date__gte=date_from,
                due_date__lte=date_to,
                due_date__lt=live_today,
            )
        elif has_range and not date_filter:
            qs = qs.filter(due_date__isnull=False, due_date__gte=date_from, due_date__lte=date_to)
        elif date_filter == 'today':
            qs = qs.filter(due_date=as_of)
        elif date_filter == 'overdue':
            qs = qs.filter(due_date__isnull=False, due_date__lt=as_of)

        created_on_or_before = (request.query_params.get('created_on_or_before') or '').strip()
        if created_on_or_before and not has_range:
            try:
                cutoff = datetime.date.fromisoformat(created_on_or_before)
                qs = qs.filter(created_at__date__lte=cutoff)
            except ValueError:
                pass

        priority = (request.query_params.get('priority') or '').strip()
        if priority:
            qs = qs.filter(priority__in=[p.strip() for p in priority.split(',') if p.strip()])

        return qs

    def _normalized_values(self, qs, *, is_subtask: bool, project_name_path: str):
        return (
            qs.annotate(
                project_name=F(project_name_path),
                is_subtask_flag=Value(1 if is_subtask else 0, output_field=IntegerField()),
                id_str=Cast('id', CharField()),
                title_str=Cast('title', CharField()),
                project_name_str=Cast('project_name', CharField()),
                priority_str=Cast('priority', CharField()),
                status_str=Cast('status', CharField()),
                completion_pct=Cast(
                    'completion_percentage',
                    DecimalField(max_digits=5, decimal_places=2),
                ),
            )
            .values(
                'id_str',
                'title_str',
                'project_name_str',
                'due_date',
                'priority_str',
                'completion_pct',
                'status_str',
                'created_at',
                'is_subtask_flag',
            )
        )

    def list(self, request, *args, **kwargs):
        from http.client import responses as HTTP_STATUS_CODES

        user = request.user
        assignee_id = (request.query_params.get('assignee') or '').strip() or str(user.id)
        as_of = self._parse_as_of(request)
        upcoming = request.query_params.get('upcoming') in ('1', 'true', 'True')

        try:
            page = max(int(request.query_params.get('page', 1)), 1)
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = min(max(int(request.query_params.get('page_size', 15)), 1), 50)
        except (TypeError, ValueError):
            page_size = 15

        task_qs = Task.objects.filter(company=user.company, assignee_id=assignee_id)
        task_qs = scope_tasks_to_user(task_qs, user)
        task_qs = apply_branch_scope(task_qs, request)
        task_qs = self._base_filters(task_qs, request, as_of)
        # Clear model Meta.ordering so UNION SELECT lists stay aligned.
        task_rows = self._normalized_values(
            task_qs.order_by(),
            is_subtask=False,
            project_name_path='project__name',
        )

        sub_qs = Subtask.objects.filter(company=user.company, assignee_id=assignee_id)
        sub_qs = scope_subtasks_to_user(sub_qs, user)
        sub_qs = apply_branch_scope(sub_qs, request)
        sub_qs = self._base_filters(sub_qs, request, as_of)
        sub_rows = self._normalized_values(
            sub_qs.order_by(),
            is_subtask=True,
            project_name_path='task__project__name',
        )

        combined = task_rows.union(sub_rows, all=True)
        # Order only by columns present in both .values() sides — ordering by
        # raw `id` injects mismatched SELECT lists and breaks PostgreSQL UNION.
        if upcoming:
            combined = combined.order_by('due_date', '-created_at', '-id_str')
        else:
            combined = combined.order_by('-created_at', '-id_str')

        total = combined.count()
        start = (page - 1) * page_size
        page_rows = list(combined[start:start + page_size])

        results = []
        for row in page_rows:
            due = row.get('due_date')
            created = row.get('created_at')
            pct = row.get('completion_pct')
            results.append({
                'id': row['id_str'],
                'title': row['title_str'],
                'project_name': row['project_name_str'] or '',
                'due_date': due.isoformat() if due else None,
                'priority': row['priority_str'],
                'completion_percentage': float(pct) if pct is not None else 0,
                'status': row['status_str'],
                'created_at': created.isoformat() if created else None,
                'is_subtask': bool(row['is_subtask_flag']),
            })

        has_next = start + page_size < total
        has_prev = page > 1
        data = {
            'count': total,
            'next': f'?page={page + 1}&page_size={page_size}' if has_next else None,
            'previous': f'?page={page - 1}&page_size={page_size}' if has_prev else None,
            'results': results,
        }
        return Response(
            {
                'data': data,
                'status_code': status.HTTP_200_OK,
                'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK],
            },
            status=status.HTTP_200_OK,
        )
