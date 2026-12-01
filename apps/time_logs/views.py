from datetime import datetime, date, timedelta
from http.client import responses as HTTP_STATUS_CODES
from rest_framework import generics, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from django.contrib.contenttypes.models import ContentType
from django.db.models import Sum, F, Q
from django.utils import timezone

from .models import TimeLog
from .serializers import TimeLogListSerializer, TimeLogSerializer
from apps.projects.models import Project
from apps.projects.selectors import (
    filter_queryset_by_project_access,
    scope_projects_to_user,
    user_can_access_project,
    user_has_company_wide_project_access,
)
from apps.tasks.models import Task, Subtask
from apps.tenancy.branch_scope import apply_branch_scope
from apps.tenancy.mixins import BranchScopedMixin
from apps.tenancy.permissions import SameTenantPermission, ErpResourcePermission
from apps.users.models import User



class TimeLogListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    queryset = TimeLog.objects.all().order_by('-date_of_work', '-created_at')
    serializer_class = TimeLogSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'time_logs'
    filterset_fields = ['date_of_work']
    # NOTE: search is handled manually in get_queryset() via Q filters
    # to support multi-field search (employee, project, notes, stage).
    # Do NOT add search_fields here — DRF’s SearchFilter would apply a second
    # AND-filter on top and break the broader Q search.

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return TimeLogListSerializer
        return TimeLogSerializer

    def get_queryset(self):
        # ── SECURITY: always scope to the authenticated user's company ──
        company = self.request.user.company
        qs = TimeLog.objects.filter(company=company).select_related(
            'user', 'project', 'project__product_type', 'content_type', 'branch',
        ).order_by('-date_of_work', '-created_at')

        start_date = (
            self.request.query_params.get('date_of_work__gte')
            or self.request.query_params.get('date_from')
        )
        end_date = (
            self.request.query_params.get('date_of_work__lte')
            or self.request.query_params.get('date_to')
        )
        if start_date:
            qs = qs.filter(date_of_work__gte=start_date)
        if end_date:
            qs = qs.filter(date_of_work__lte=end_date)

        # Handle comma-separated multi-select filters
        for param, field in [('project', 'project_id'), ('user', 'user_id'), ('stage', 'stage'), ('category', 'category')]:
            val = self.request.query_params.get(param)
            if val:
                values = [v.strip() for v in val.split(',') if v.strip()]
                if values:
                    qs = qs.filter(**{f"{field}__in": values})

        # Date range literal filters
        date_range = self.request.query_params.get('date_range')
        if date_range == 'today':
            qs = qs.filter(date_of_work=timezone.now().date())
        elif date_range == 'this_week':
            start, end = self._get_week_range()
            qs = qs.filter(date_of_work__range=[start, end])
        elif date_range == 'this_month':
            start, end = self._get_month_range()
            qs = qs.filter(date_of_work__range=[start, end])
        elif date_range == 'last_7_days':
            qs = qs.filter(date_of_work__gte=timezone.now().date() - timedelta(days=7))
        elif date_range == 'last_30_days':
            qs = qs.filter(date_of_work__gte=timezone.now().date() - timedelta(days=30))

        # ── Search: match across employee name, project name, notes, stage ──
        # NOTE: The custom get_queryset() overrides DRF's SearchFilter backend,
        # so we apply the `search` param manually here using Q filters.
        search = self.request.query_params.get('search', '').strip()
        if search:
            # TimeLogs use a GenericForeignKey to link to Tasks/Subtasks.
            # We find the matching task/subtask IDs first, then include them in the query.
            matching_task_ids = Task.objects.filter(title__icontains=search).values_list('id', flat=True)
            matching_subtask_ids = Subtask.objects.filter(title__icontains=search).values_list('id', flat=True)

            qs = qs.filter(
                Q(user__full_name__icontains=search) |
                Q(project__name__icontains=search)   |
                Q(notes__icontains=search)            |
                Q(stage__icontains=search)            |
                Q(object_id__in=list(matching_task_ids) + list(matching_subtask_ids))
            )

        user = self.request.user
        # Restrict to accessible projects; non-leadership roles only see own logs within those.
        qs = filter_queryset_by_project_access(qs, user, project_lookup='project')
        if getattr(user, 'role', 'employee') not in ['admin', 'ceo', 'manager', 'coordinator'] and not getattr(user, 'is_superuser', False):
            qs = qs.filter(user=user)
        return apply_branch_scope(qs, self.request)

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

    def _get_week_range(self):
        today = timezone.now().date()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        return (start_of_week, end_of_week)

    def _get_month_range(self):
        today = timezone.now().date()
        start_of_month = today.replace(day=1)
        next_month = start_of_month.replace(day=28) + timedelta(days=4)
        end_of_month = next_month - timedelta(days=next_month.day)
        return (start_of_month, end_of_month)


class TimeLogDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = TimeLogSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'time_logs'
    filterset_fields = ['user', 'project', 'date_of_work', 'category', 'stage']
    search_fields = ['notes']

    def get_queryset(self):
        user = self.request.user
        qs = TimeLog.objects.filter(company=user.company).order_by('-date_of_work', '-created_at')
        qs = filter_queryset_by_project_access(qs, user, project_lookup='project')
        if getattr(user, 'role', 'employee') not in ['admin', 'ceo', 'manager', 'coordinator'] and not getattr(user, 'is_superuser', False):
            qs = qs.filter(user=user)
        return qs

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
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)

    def _get_week_range(self):
        today = timezone.now().date()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        return (start_of_week, end_of_week)

    def _get_month_range(self):
        today = timezone.now().date()
        start_of_month = today.replace(day=1)
        next_month = start_of_month.replace(day=28) + timedelta(days=4)
        end_of_month = next_month - timedelta(days=next_month.day)
        return (start_of_month, end_of_month)


class TimeLogEmployeeSummaryAPIView(BranchScopedMixin, generics.GenericAPIView):
    queryset = TimeLog.objects.all().order_by('-date_of_work', '-created_at')
    serializer_class = TimeLogSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'time_logs'
    filterset_fields = ['user', 'project', 'date_of_work', 'category', 'stage']
    search_fields = ['notes']

    def _get_week_range(self):
        today = timezone.now().date()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        return (start_of_week, end_of_week)

    def _get_month_range(self):
        today = timezone.now().date()
        start_of_month = today.replace(day=1)
        next_month = start_of_month.replace(day=28) + timedelta(days=4)
        end_of_month = next_month - timedelta(days=next_month.day)
        return (start_of_month, end_of_month)

    def employee_summary(self, request):
        company = request.user.company
        user_id = request.query_params.get('user_id')
        if not user_id:
            user = request.user
        else:
            # ── SECURITY: ensure the requested user belongs to the same company ──
            user = User.objects.get(id=user_id, company=company)
            if getattr(request.user, 'role', 'employee') not in ['admin', 'ceo', 'manager', 'coordinator'] and user != request.user:
                return Response({'detail': 'Not permitted'}, status=status.HTTP_403_FORBIDDEN)
        # ── SECURITY: company + accessible projects only ──
        qs = TimeLog.objects.filter(user=user, company=company)
        qs = filter_queryset_by_project_access(qs, request.user, project_lookup='project')
        qs = apply_branch_scope(qs, request)
        start_week, end_week = self._get_week_range()
        start_month, end_month = self._get_month_range()
        today = timezone.now().date()

        def aggregate_period(queryset):
            res = queryset.aggregate(
                total=Sum('hours_spent'),
                task_time=Sum('hours_spent', filter=Q(category='task_time')),
                revision_time=Sum('hours_spent', filter=Q(category='revision_time')),
                followup_time=Sum('hours_spent', filter=Q(category='followup_time')),
                subtask_time=Sum('hours_spent', filter=Q(category='subtask_time')),
            )
            return {k: float(v or 0) for k, v in res.items()}

        period = request.query_params.get('period', 'week')
        if period == 'week':
            chart_qs = qs.filter(date_of_work__range=[start_week, end_week])
        elif period == 'month':
            chart_qs = qs.filter(date_of_work__range=[start_month, end_month])
        else:
            last_30 = timezone.now().date() - timedelta(days=30)
            chart_qs = qs.filter(date_of_work__gte=last_30)

        task_ctype = ContentType.objects.get_for_model(Task)
        task_ids = chart_qs.filter(content_type=task_ctype).values_list('object_id', flat=True).distinct()
        tasks_worked_on = []
        # ── SECURITY: scope tasks to the same company ──
        for t_obj in Task.objects.filter(id__in=task_ids, company=company):
            tasks_worked_on.append({'id': t_obj.id, 'name': t_obj.title, 'code': t_obj.task_code})

        task_id = request.query_params.get('task_id')
        if task_id:
            qs = qs.filter(content_type=task_ctype, object_id=task_id)
            chart_qs = chart_qs.filter(content_type=task_ctype, object_id=task_id)

        this_week = aggregate_period(qs.filter(date_of_work__range=[start_week, end_week]))
        this_month = aggregate_period(qs.filter(date_of_work__range=[start_month, end_month]))
        all_time = aggregate_period(qs)
        # Sum ALL categories per day — callers previously used .find() on a
        # category-split breakdown and only saw one category (often revision_time).
        daily_breakdown = list(
            chart_qs.values('date_of_work')
            .annotate(total=Sum('hours_spent'))
            .order_by('date_of_work')
        )
        for row in daily_breakdown:
            row['total'] = float(row['total'] or 0)
            if hasattr(row['date_of_work'], 'isoformat'):
                row['date_of_work'] = row['date_of_work'].isoformat()
        today_total = float(
            qs.filter(date_of_work=today).aggregate(t=Sum('hours_spent'))['t'] or 0
        )
        # Optional dashboard filter: single day (`date`) or custom range (`date_from`/`date_to`)
        as_of = (request.query_params.get('date') or '').strip()
        date_from = (request.query_params.get('date_from') or '').strip()
        date_to = (request.query_params.get('date_to') or '').strip()
        for_date_total = None
        for_range_total = None
        if date_from and date_to:
            for_range_total = float(
                qs.filter(date_of_work__range=[date_from, date_to]).aggregate(t=Sum('hours_spent'))['t'] or 0
            )
            for_date_total = for_range_total
        elif as_of:
            for_date_total = float(
                qs.filter(date_of_work=as_of).aggregate(t=Sum('hours_spent'))['t'] or 0
            )
        return Response({
            'this_week': this_week,
            'this_month': this_month,
            'all_time': all_time,
            'today': today_total,
            'for_date': for_date_total,
            'for_range': for_range_total,
            'date_from': date_from or None,
            'date_to': date_to or None,
            'daily_breakdown': daily_breakdown,
            'tasks_worked_on': tasks_worked_on,
        })

    def get(self, request, *args, **kwargs):
        return self.employee_summary(request, *args, **kwargs)


class TimeLogTeamWorkloadAPIView(BranchScopedMixin, generics.GenericAPIView):
    queryset = TimeLog.objects.all().order_by('-date_of_work', '-created_at')
    serializer_class = TimeLogSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'time_logs'
    filterset_fields = ['user', 'project', 'date_of_work', 'category', 'stage']
    search_fields = ['notes']

    def _get_week_range(self, today=None, offset=0):
        if not today:
            today = timezone.now().date()
        start_of_week = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
        end_of_week = start_of_week + timedelta(days=6)
        return (start_of_week, end_of_week)

    def _get_month_range(self, today=None, offset=0):
        if not today:
            today = timezone.now().date()
        year = today.year
        month = today.month + offset
        while month < 1:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        
        start_of_month = date(year, month, 1)
        if month == 12:
            end_of_month = date(year, 12, 31)
        else:
            end_of_month = date(year, month + 1, 1) - timedelta(days=1)
        return (start_of_month, end_of_month)

    def team_workload(self, request):
        if getattr(request.user, 'role', 'employee') not in ['admin', 'ceo', 'manager', 'coordinator']:
            return Response({'detail': 'Not permitted'}, status=status.HTTP_403_FORBIDDEN)
        company = request.user.company
        today = timezone.now().date()
        
        start_week, end_week = self._get_week_range(today, 0)
        start_prev_week, end_prev_week = self._get_week_range(today, -1)
        start_month, end_month = self._get_month_range(today, 0)
        start_prev_month, end_prev_month = self._get_month_range(today, -1)
        
        period = request.query_params.get('period', 'this_month')
        start_date_param = request.query_params.get('start_date')
        end_date_param = request.query_params.get('end_date')
        
        filter_range = None
        if period == 'this_week':
            filter_range = [start_week, end_week]
        elif period in ['previous_week', 'last_week']:
            filter_range = [start_prev_week, end_prev_week]
        elif period == 'this_month':
            filter_range = [start_month, end_month]
        elif period in ['previous_month', 'last_month']:
            filter_range = [start_prev_month, end_prev_month]
        elif period == 'all_time':
            filter_range = None
        elif period == 'custom' and start_date_param and end_date_param:
            try:
                s_d = datetime.strptime(start_date_param, '%Y-%m-%d').date()
                e_d = datetime.strptime(end_date_param, '%Y-%m-%d').date()
                filter_range = [s_d, e_d]
            except Exception:
                filter_range = [start_month, end_month]
        else:
            filter_range = [start_month, end_month]
            
        users = User.objects.filter(company=company, is_active=True)
        workload = []
        
        for user in users:
            user_logs = filter_queryset_by_project_access(
                TimeLog.objects.filter(user=user, company=company),
                request.user,
                project_lookup='project',
            )

            # Period totals
            total_week = user_logs.filter(date_of_work__range=[start_week, end_week]).aggregate(t=Sum('hours_spent'))['t'] or 0
            total_prev_week = user_logs.filter(date_of_work__range=[start_prev_week, end_prev_week]).aggregate(t=Sum('hours_spent'))['t'] or 0
            total_month = user_logs.filter(date_of_work__range=[start_month, end_month]).aggregate(t=Sum('hours_spent'))['t'] or 0
            total_prev_month = user_logs.filter(date_of_work__range=[start_prev_month, end_prev_month]).aggregate(t=Sum('hours_spent'))['t'] or 0
            total_all_time = user_logs.aggregate(t=Sum('hours_spent'))['t'] or 0
            
            if filter_range:
                selected_qs = user_logs.filter(date_of_work__range=filter_range)
            else:
                selected_qs = user_logs
                
            selected_period_hours = selected_qs.aggregate(t=Sum('hours_spent'))['t'] or 0
            
            # Category breakdown for selected period
            task_time = selected_qs.filter(category='task_time').aggregate(t=Sum('hours_spent'))['t'] or 0
            revision_time = selected_qs.filter(category='revision_time').aggregate(t=Sum('hours_spent'))['t'] or 0
            followup_time = selected_qs.filter(category='followup_time').aggregate(t=Sum('hours_spent'))['t'] or 0
            subtask_time = selected_qs.filter(category='subtask_time').aggregate(t=Sum('hours_spent'))['t'] or 0
            
            # Tasks stats for user
            user_tasks = Task.objects.filter(Q(assignee=user) | Q(secondary_assignee=user), company=company)
            active_tasks = user_tasks.filter(status__in=['created', 'assigned', 'in_progress', 'revision_needed']).count()
            completed_tasks = user_tasks.filter(status='completed').count()
            overdue_tasks = user_tasks.exclude(status__in=['completed', 'approved', 'cancelled']).filter(due_date__lt=today).count()
            
            # Capacity % calculation: 40h expected capacity for week view, 160h for month view
            expected_hours = 40.0 if 'week' in period else 160.0
            capacity_pct = min(round((float(selected_period_hours) / expected_hours) * 100, 1), 100.0) if expected_hours > 0 else 0
            
            workload.append({
                'user_id': str(user.id),
                'user_name': user.full_name,
                'role': user.role,
                'initials': user.initials,
                'hours_this_week': float(total_week),
                'hours_prev_week': float(total_prev_week),
                'hours_this_month': float(total_month),
                'hours_prev_month': float(total_prev_month),
                'hours_all_time': float(total_all_time),
                'selected_period_hours': float(selected_period_hours),
                'task_time': float(task_time),
                'revision_time': float(revision_time),
                'followup_time': float(followup_time),
                'subtask_time': float(subtask_time),
                'active_tasks': active_tasks,
                'completed_tasks': completed_tasks,
                'overdue_tasks': overdue_tasks,
                'capacity_pct': capacity_pct,
            })
            
        return Response({
            'team_workload': workload,
            'period': period,
            'date_range': {
                'start_week': start_week.strftime('%Y-%m-%d'),
                'end_week': end_week.strftime('%Y-%m-%d'),
                'start_prev_week': start_prev_week.strftime('%Y-%m-%d'),
                'end_prev_week': end_prev_week.strftime('%Y-%m-%d'),
                'start_month': start_month.strftime('%Y-%m-%d'),
                'end_month': end_month.strftime('%Y-%m-%d'),
                'start_prev_month': start_prev_month.strftime('%Y-%m-%d'),
                'end_prev_month': end_prev_month.strftime('%Y-%m-%d'),
            }
        })

    def get(self, request, *args, **kwargs):
        return self.team_workload(request, *args, **kwargs)


class TimeLogProjectSummaryAPIView(BranchScopedMixin, generics.GenericAPIView):
    queryset = TimeLog.objects.all().order_by('-date_of_work', '-created_at')
    serializer_class = TimeLogSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'time_logs'
    filterset_fields = ['user', 'project', 'date_of_work', 'category', 'stage']
    search_fields = ['notes']

    def _get_week_range(self):
        today = timezone.now().date()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        return (start_of_week, end_of_week)

    def _get_month_range(self):
        today = timezone.now().date()
        start_of_month = today.replace(day=1)
        next_month = start_of_month.replace(day=28) + timedelta(days=4)
        end_of_month = next_month - timedelta(days=next_month.day)
        return (start_of_month, end_of_month)

    def project_summary(self, request):
        project_id = request.query_params.get('project_id')
        if not project_id:
            return Response({'detail': 'project_id required'}, status=status.HTTP_400_BAD_REQUEST)
        company = request.user.company
        project = Project.objects.filter(id=project_id, company=company).first()
        if not project or not user_can_access_project(request.user, project):
            return Response({'detail': 'Project not found.'}, status=status.HTTP_404_NOT_FOUND)
        qs = TimeLog.objects.filter(project_id=project_id, company=company)
        qs = filter_queryset_by_project_access(qs, request.user, project_lookup='project')
        if getattr(request.user, 'role', 'employee') not in ['admin', 'ceo', 'manager', 'coordinator'] and not getattr(request.user, 'is_superuser', False):
            qs = qs.filter(user=request.user)
        total_actual = qs.aggregate(total=Sum('hours_spent'))['total'] or 0
        task_time = qs.filter(category='task_time').aggregate(t=Sum('hours_spent'))['t'] or 0
        revision_time = qs.filter(category='revision_time').aggregate(t=Sum('hours_spent'))['t'] or 0
        followup_time = qs.filter(category='followup_time').aggregate(t=Sum('hours_spent'))['t'] or 0
        subtask_time = qs.filter(category='subtask_time').aggregate(t=Sum('hours_spent'))['t'] or 0
        estimated = project.estimated_hours if hasattr(project, 'estimated_hours') else 0
        return Response({'total_estimated': estimated, 'total_actual': total_actual, 'task_time': task_time, 'revision_time': revision_time, 'followup_time': followup_time, 'subtask_time': subtask_time, 'net_productive_time': task_time + subtask_time})

    def get(self, request, *args, **kwargs):
        return self.project_summary(request, *args, **kwargs)


class TimeLogProjectTimeOverviewAPIView(BranchScopedMixin, generics.GenericAPIView):
    queryset = TimeLog.objects.all().order_by('-date_of_work', '-created_at')
    serializer_class = TimeLogSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'time_logs'
    filterset_fields = ['user', 'project', 'date_of_work', 'category', 'stage']
    search_fields = ['notes']

    def _get_week_range(self):
        today = timezone.now().date()
        start_of_week = today - timedelta(days=today.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        return (start_of_week, end_of_week)

    def _get_month_range(self):
        today = timezone.now().date()
        start_of_month = today.replace(day=1)
        next_month = start_of_month.replace(day=28) + timedelta(days=4)
        end_of_month = next_month - timedelta(days=next_month.day)
        return (start_of_month, end_of_month)

    def project_time_overview(self, request):
        """
        Returns time-log aggregates grouped by project for the dashboard.
        Shows all projects with their hours, member counts, and category breakdowns.
        """
        company = request.user.company
        projects_qs = scope_projects_to_user(
            Project.objects.filter(company=company).exclude(status='archived'),
            request.user,
        )
        time_logs_qs = TimeLog.objects.filter(company=company)
        time_logs_qs = filter_queryset_by_project_access(time_logs_qs, request.user, project_lookup='project')
        time_logs_qs = apply_branch_scope(time_logs_qs, request)

        is_admin_manager = getattr(request.user, 'role', 'employee') in ['admin', 'ceo', 'manager', 'coordinator'] or getattr(request.user, 'is_superuser', False)
        if not is_admin_manager:
            time_logs_qs = time_logs_qs.filter(user=request.user)
        else:
            val = request.query_params.get('user')
            if val:
                values = [v.strip() for v in val.split(',') if v.strip()]
                if values:
                    # ── SECURITY: only allow filtering by users within the same company ──
                    allowed_user_ids = list(
                        User.objects.filter(company=company, id__in=values).values_list('id', flat=True)
                    )
                    time_logs_qs = time_logs_qs.filter(user_id__in=allowed_user_ids)

        # Apply common filters
        for param, field in [('project', 'project_id'), ('stage', 'stage'), ('category', 'category')]:
            val = request.query_params.get(param)
            if val:
                values = [v.strip() for v in val.split(',') if v.strip()]
                if values:
                    time_logs_qs = time_logs_qs.filter(**{f"{field}__in": values})
                    if param == 'project':
                        projects_qs = projects_qs.filter(id__in=values)

        search = request.query_params.get('search', '').strip()
        if search:
            matching_task_ids = Task.objects.filter(title__icontains=search).values_list('id', flat=True)
            matching_subtask_ids = Subtask.objects.filter(title__icontains=search).values_list('id', flat=True)

            time_logs_qs = time_logs_qs.filter(
                Q(user__full_name__icontains=search) |
                Q(project__name__icontains=search)   |
                Q(notes__icontains=search)            |
                Q(stage__icontains=search)            |
                Q(object_id__in=list(matching_task_ids) + list(matching_subtask_ids))
            )


        date_from = (request.query_params.get('date_from') or '').strip()
        date_to = (request.query_params.get('date_to') or '').strip()
        date_range = request.query_params.get('date_range')
        if date_from and date_to:
            time_logs_qs = time_logs_qs.filter(date_of_work__range=[date_from, date_to])
        elif date_range == 'today':
            time_logs_qs = time_logs_qs.filter(date_of_work=timezone.now().date())
        elif date_range == 'this_week':
            start, end = self._get_week_range()
            time_logs_qs = time_logs_qs.filter(date_of_work__range=[start, end])
        elif date_range == 'this_month':
            start, end = self._get_month_range()
            time_logs_qs = time_logs_qs.filter(date_of_work__range=[start, end])
        elif date_range == 'last_7_days':
            time_logs_qs = time_logs_qs.filter(date_of_work__gte=timezone.now().date() - timedelta(days=7))
        elif date_range == 'last_30_days':
            time_logs_qs = time_logs_qs.filter(date_of_work__gte=timezone.now().date() - timedelta(days=30))

        projects_qs = apply_branch_scope(projects_qs, request)
        results = []
        grand_total = 0
        for project in projects_qs.order_by('-created_at'):
            logs = time_logs_qs.filter(project=project)
            agg = logs.aggregate(
                total=Sum('hours_spent'),
                task_time=Sum('hours_spent', filter=Q(category='task_time')),
                revision_time=Sum('hours_spent', filter=Q(category='revision_time')),
                followup_time=Sum('hours_spent', filter=Q(category='followup_time')),
                subtask_time=Sum('hours_spent', filter=Q(category='subtask_time')),
            )
            total = float(agg['total'] or 0)
            if total > 0:
                grand_total += total
                member_count = project.team_members.count()
                task_count = project.tasks.count()
                results.append({
                    'id': str(project.id), 'name': project.name, 'code': project.code,
                    'status': project.status, 'total_hours': total,
                    'task_time': float(agg['task_time'] or 0),
                    'revision_time': float(agg['revision_time'] or 0),
                    'followup_time': float(agg['followup_time'] or 0),
                    'subtask_time': float(agg['subtask_time'] or 0),
                    'member_count': member_count, 'task_count': task_count,
                })
        for r in results:
            r['percentage'] = round(r['total_hours'] / grand_total * 100, 1) if grand_total > 0 else 0
        results.sort(key=lambda x: x['total_hours'], reverse=True)

        start_week, end_week = self._get_week_range()
        start_month, end_month = self._get_month_range()
        today_date = timezone.now().date()
        global_agg = time_logs_qs.aggregate(
            total=Sum('hours_spent'),
            task_time=Sum('hours_spent', filter=Q(category='task_time')),
            revision_time=Sum('hours_spent', filter=Q(category='revision_time')),
            followup_time=Sum('hours_spent', filter=Q(category='followup_time')),
            subtask_time=Sum('hours_spent', filter=Q(category='subtask_time')),
            this_week=Sum('hours_spent', filter=Q(date_of_work__range=[start_week, end_week])),
            this_month=Sum('hours_spent', filter=Q(date_of_work__range=[start_month, end_month])),
            today=Sum('hours_spent', filter=Q(date_of_work=today_date)),
        )
        # ── SECURITY: count active employees from this company only ──
        active_employees = User.objects.filter(
            company=company, is_active=True,
            id__in=time_logs_qs.values_list('user_id', flat=True).distinct(),
        ).count()
        task_time = float(global_agg['task_time'] or 0)
        subtask_time = float(global_agg['subtask_time'] or 0)
        billable_approx = task_time + subtask_time

        stage_agg_raw = time_logs_qs.values('stage').annotate(total_hours=Sum('hours_spent')).order_by('-total_hours')
        stage_breakdown = []
        for stg in stage_agg_raw:
            stg_name = stg['stage'] or 'Uncategorized'
            stg_total = float(stg['total_hours'] or 0)
            if stg_total > 0:
                pct = round((stg_total / float(global_agg['total'] or 1)) * 100, 1)
                stage_breakdown.append({'name': stg_name, 'hours': stg_total, 'pct': pct})

        return Response({
            'projects': results,
            'kpis': {
                'total': float(global_agg['total'] or 0),
                'task_time': task_time,
                'revision_time': float(global_agg['revision_time'] or 0),
                'followup_time': float(global_agg['followup_time'] or 0),
                'subtask_time': subtask_time,
                'billable': billable_approx,
                'employees_logged': active_employees,
                'this_week': float(global_agg['this_week'] or 0),
                'this_month': float(global_agg['this_month'] or 0),
                'today': float(global_agg['today'] or 0),
            },
            'stage_breakdown': stage_breakdown,
        })

    def get(self, request, *args, **kwargs):
        return self.project_time_overview(request, *args, **kwargs)
