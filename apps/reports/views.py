import csv
import io
import logging
from datetime import timedelta, datetime, time as dt_time
from http.client import responses as HTTP_STATUS_CODES

from django.db.models import Count, Sum, Q, F, Avg, FloatField, ExpressionWrapper, OuterRef, Subquery, CharField, Value
from django.db.models.functions import Cast, Coalesce, TruncDate
from django.db.models import DateField
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.projects.models import Project, ProjectStatus, StageInstance
from apps.projects.selectors import filter_active_projects, scope_projects_to_user, scope_tasks_to_user, user_can_access_project
from apps.tasks.models import Task, TaskStatus
from apps.users.models import User
from apps.tenancy.permissions import SameTenantPermission, ErpResourcePermission
from apps.tenancy.branch_scope import apply_branch_scope

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _date_range_from_params(request):
    """Parse date_from / date_to from query params; return (date_from, date_to) or (None, None)."""
    preset = request.query_params.get('preset', '')
    today = timezone.now().date()

    if preset == 'today':
        return today, today
    elif preset == 'this_week':
        return today - timedelta(days=today.weekday()), today
    elif preset == 'this_month':
        return today.replace(day=1), today
    elif preset == 'this_quarter':
        q_start_month = ((today.month - 1) // 3) * 3 + 1
        return today.replace(month=q_start_month, day=1), today
    else:
        date_from_str = request.query_params.get('date_from')
        date_to_str = request.query_params.get('date_to')
        try:
            date_from = datetime.strptime(date_from_str, '%Y-%m-%d').date() if date_from_str else None
            date_to = datetime.strptime(date_to_str, '%Y-%m-%d').date() if date_to_str else None
        except ValueError:
            date_from = date_to = None
        return date_from, date_to


def _csv_response(filename, headers, rows):
    """Build a CSV HttpResponse."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return response


def _is_admin_or_manager(user):
    return getattr(user, 'role', '') in ('admin', 'ceo', 'manager')


# ─────────────────────────────────────────────────────────────────────────────
# 1. Dashboard Summary (existing, unchanged)
# ─────────────────────────────────────────────────────────────────────────────

class DashboardSummaryAPIView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request, *args, **kwargs):
        try:
            company = request.company

            today = timezone.now().date()
            date_from, date_to = _date_range_from_params(request)
            # Legacy single-day dashboard param → treat as a one-day range.
            if date_from is None and date_to is None:
                legacy_date = (request.query_params.get('date') or '').strip()
                if legacy_date:
                    try:
                        date_from = date_to = datetime.strptime(legacy_date, '%Y-%m-%d').date()
                    except ValueError:
                        date_from = date_to = None
            has_range = date_from is not None and date_to is not None
            if has_range and date_from > date_to:
                date_from, date_to = date_to, date_from

            projects = scope_projects_to_user(Project.objects.filter(company=company), request.user)
            tasks = scope_tasks_to_user(Task.objects.filter(company=company), request.user)

            projects = apply_branch_scope(projects, request)
            tasks = apply_branch_scope(tasks, request)

            # Strict in-range: only count records whose created_at falls inside From–To.
            if has_range:
                projects = projects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)
                tasks = tasks.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)

            total_projects = projects.count()
            active_projects = filter_active_projects(projects).count()

            total_tasks = tasks.count()
            pending_tasks = tasks.exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED]).count()

            total_revenue = 0
            if request.user.role in ['admin', 'ceo', 'manager']:
                total_revenue = projects.aggregate(total=Sum('estimated_revenue'))['total'] or 0

            prefs = company.preferences.get('project_defaults', {})
            risk_delay_percentage = float(prefs.get('risk_delay_percentage', 50))
            risk_overdue_days = int(prefs.get('risk_overdue_days', 2))
            terminal_statuses = [TaskStatus.COMPLETED, TaskStatus.CANCELLED]

            projects_with_counts = projects.exclude(
                status__in=[ProjectStatus.COMPLETED, ProjectStatus.ARCHIVED, ProjectStatus.CANCELLED]
            ).annotate(
                task_count=Count('tasks', distinct=True),
                delayed_task_count=Count('tasks', filter=Q(
                    tasks__due_date__lt=today
                ) & ~Q(tasks__status__in=terminal_statuses), distinct=True),
                severely_overdue_task_count=Count('tasks', filter=Q(
                    tasks__due_date__lte=today - timedelta(days=risk_overdue_days)
                ) & ~Q(tasks__status__in=terminal_statuses), distinct=True)
            )

            projects_at_risk = 0
            projects_planning = 0
            projects_delayed = 0
            projects_on_track = 0

            for p in projects_with_counts:
                is_at_risk = False
                if p.severely_overdue_task_count > 0:
                    is_at_risk = True
                elif p.task_count > 0 and (p.delayed_task_count * 100.0 / p.task_count) >= risk_delay_percentage:
                    is_at_risk = True

                if p.status == ProjectStatus.DRAFT:
                    projects_planning += 1
                elif is_at_risk:
                    projects_at_risk += 1
                elif p.planned_end_date and p.planned_end_date < today:
                    projects_delayed += 1
                else:
                    projects_on_track += 1

            recent_projects = projects.order_by('-created_at')[:5].values('id', 'name', 'status', 'completion_percentage')

            completed_tasks = tasks.filter(status=TaskStatus.COMPLETED)
            completed_tasks = completed_tasks.annotate(
                effective_start_date=Coalesce('actual_start_date', Cast('created_at', output_field=DateField())),
                effective_end_date=Coalesce('actual_end_date', Cast('completion_date', output_field=DateField()))
            )

            if has_range:
                range_start = timezone.make_aware(datetime.combine(date_from, dt_time.min))
                range_end = timezone.make_aware(datetime.combine(date_to, dt_time.max))
                completed_tasks = completed_tasks.filter(
                    Q(effective_end_date__gte=date_from, effective_end_date__lte=date_to) |
                    (Q(effective_end_date__isnull=True) & Q(updated_at__range=(range_start, range_end)))
                )

            tasks_completed_count = completed_tasks.count()
            completed_with_due = completed_tasks.filter(due_date__isnull=False)
            on_time_count = completed_with_due.filter(effective_end_date__lte=F('due_date')).count()
            on_time_pct = int(on_time_count * 100 / completed_with_due.count()) if completed_with_due.exists() else (100 if tasks_completed_count > 0 else 0)

            completed_with_dates = completed_tasks.filter(effective_start_date__isnull=False, effective_end_date__isnull=False)
            date_pairs = list(completed_with_dates.values_list('effective_start_date', 'effective_end_date'))
            durations = [(end - start).days for start, end in date_pairs if start and end]
            avg_task_duration = round(sum(durations) / len(durations), 1) if durations else 0.0

            from apps.reviews.models import Review, ReviewStatus
            from apps.follow_ups.models import FollowUp, FollowUpStatus

            reviews = Review.objects.filter(company=company)
            reviews = apply_branch_scope(reviews, request)
            if request.user.role not in ['admin', 'ceo', 'manager']:
                reviews = reviews.filter(
                    Q(reviewer=request.user) |
                    Q(task__assignee=request.user) |
                    Q(review_requested_by=request.user)
                )

            completed_reviews = reviews.filter(status__in=[ReviewStatus.APPROVED, ReviewStatus.REJECTED, ReviewStatus.CLOSED])
            if has_range:
                range_start = timezone.make_aware(datetime.combine(date_from, dt_time.min))
                range_end = timezone.make_aware(datetime.combine(date_to, dt_time.max))
                completed_reviews = completed_reviews.filter(updated_at__range=(range_start, range_end))
            reviews_completed_count = completed_reviews.count()
            reviews_approved_count = completed_reviews.filter(status=ReviewStatus.APPROVED).count()

            open_tasks = tasks.exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED])
            if has_range:
                tasks_due_today_count = open_tasks.filter(
                    due_date__gte=date_from, due_date__lte=date_to
                ).count()
                overdue_tasks_count = open_tasks.filter(
                    due_date__gte=date_from, due_date__lte=date_to, due_date__lt=today
                ).count()
            else:
                tasks_due_today_count = open_tasks.filter(due_date=today).count()
                overdue_tasks_count = open_tasks.filter(due_date__lt=today).count()

            reviews_pending_qs = reviews.filter(status__in=[ReviewStatus.PENDING, ReviewStatus.UNDER_REVIEW])
            if has_range:
                reviews_pending_qs = reviews_pending_qs.filter(
                    created_at__date__gte=date_from, created_at__date__lte=date_to
                )
            reviews_pending_count = reviews_pending_qs.count()

            follow_ups = FollowUp.objects.filter(company=company)
            follow_ups = apply_branch_scope(follow_ups, request)
            if request.user.role not in ['admin', 'ceo', 'manager']:
                follow_ups = follow_ups.filter(assignee=request.user)
            follow_ups_open = follow_ups.exclude(status__in=[FollowUpStatus.COMPLETED, FollowUpStatus.CANCELLED])
            if has_range:
                follow_ups_overdue_count = follow_ups_open.filter(
                    due_date__gte=date_from, due_date__lte=date_to, due_date__lt=today
                ).count()
            else:
                follow_ups_overdue_count = follow_ups_open.filter(due_date__lt=today).count()

            # Projects by current (in-progress) stage — avoids paginated list derivation on FE.
            # Prefer explicit in_progress; else earliest open stage on THIS project only
            current_stage_sq = StageInstance.objects.filter(
                project_id=OuterRef('pk'),
                status=StageInstance.StageStatus.IN_PROGRESS,
            ).order_by('order').values('name')[:1]
            open_stage_sq = StageInstance.objects.filter(
                project_id=OuterRef('pk'),
            ).exclude(
                status__in=[
                    StageInstance.StageStatus.COMPLETED,
                    StageInstance.StageStatus.SKIPPED,
                ],
            ).order_by('order').values('name')[:1]
            stage_distribution = list(
                projects.annotate(
                    curr_stage=Coalesce(
                        Subquery(current_stage_sq, output_field=CharField()),
                        Subquery(open_stage_sq, output_field=CharField()),
                        Value('—'),
                    )
                )
                .values('curr_stage')
                .annotate(count=Count('id'))
                .order_by('-count')[:8]
            )

            health_total = projects_on_track + projects_at_risk + projects_delayed

            return Response({
                'as_of_date': (date_to or today).isoformat(),
                'date_from': date_from.isoformat() if date_from else None,
                'date_to': date_to.isoformat() if date_to else None,
                'total_projects': total_projects,
                'active_projects': active_projects,
                'projects_at_risk': projects_at_risk,
                'projects_planning': projects_planning,
                'projects_delayed': projects_delayed,
                'projects_on_track': projects_on_track,
                'health_total': health_total,
                'total_tasks': total_tasks,
                'pending_tasks': pending_tasks,
                'active_tasks': pending_tasks,
                'total_revenue': total_revenue,
                'recent_projects': recent_projects,
                'tasks_completed_count': tasks_completed_count,
                'on_time_pct': on_time_pct,
                'avg_task_duration': avg_task_duration,
                'reviews_completed_count': reviews_completed_count,
                'reviews_approved_count': reviews_approved_count,
                'overdue_tasks_count': overdue_tasks_count,
                'tasks_due_today_count': tasks_due_today_count,
                'reviews_pending_count': reviews_pending_count,
                'follow_ups_overdue_count': follow_ups_overdue_count,
                'stage_distribution': [
                    {'name': row['curr_stage'], 'count': row['count']} for row in stage_distribution
                ],
            })
        except Exception as e:
            logger.error(f"Error in DashboardSummaryAPIView: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 2. Project Health Summary  (Project Status Report)
# ─────────────────────────────────────────────────────────────────────────────

class ProjectHealthReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            company = request.company
            today = timezone.now().date()
            projects = scope_projects_to_user(Project.objects.filter(company=company), request.user)
            projects = apply_branch_scope(projects, request)

            # Filters
            project_id = request.query_params.get('project')
            if project_id:
                projects = projects.filter(id=project_id)
            status_filter = request.query_params.get('status')
            if status_filter:
                projects = projects.filter(status=status_filter)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                projects = projects.filter(created_at__date__gte=date_from)
            if date_to:
                projects = projects.filter(created_at__date__lte=date_to)

            terminal_statuses = [TaskStatus.COMPLETED, TaskStatus.CANCELLED]
            rows = []
            for p in projects.order_by('-created_at'):
                total_tasks = p.tasks.count()
                completed_tasks = p.tasks.filter(status=TaskStatus.COMPLETED).count()
                overdue_tasks = p.tasks.exclude(status__in=terminal_statuses).filter(due_date__lt=today).count()
                planned_end = p.planned_end_date
                actual_end = p.actual_end_date
                days_variance = None
                if planned_end and actual_end:
                    days_variance = (actual_end - planned_end).days
                elif planned_end and p.status not in [ProjectStatus.COMPLETED, ProjectStatus.CANCELLED]:
                    days_variance = (today - planned_end).days if today > planned_end else 0

                # Health
                if p.status in [ProjectStatus.CANCELLED, ProjectStatus.ARCHIVED]:
                    health = 'Cancelled/Archived'
                elif overdue_tasks > 0:
                    health = 'At Risk'
                elif planned_end and today > planned_end and p.status != ProjectStatus.COMPLETED:
                    health = 'Delayed'
                else:
                    health = 'On Track'

                row = {
                    'id': str(p.id),
                    'name': p.name,
                    'code': p.code,
                    'client': p.client_name,
                    'status': p.status,
                    'priority': getattr(p, 'priority', ''),
                    'owner': p.owner.full_name if p.owner else '',
                    'planned_start': str(p.planned_start_date) if p.planned_start_date else '',
                    'planned_end': str(planned_end) if planned_end else '',
                    'actual_end': str(actual_end) if actual_end else '',
                    'days_variance': days_variance,
                    'completion_percentage': float(p.completion_percentage or 0),
                    'total_tasks': total_tasks,
                    'completed_tasks': completed_tasks,
                    'overdue_tasks': overdue_tasks,
                    'health': health,
                }
                if _is_admin_or_manager(request.user):
                    row['estimated_revenue'] = float(p.estimated_revenue or 0) if hasattr(p, 'estimated_revenue') else 0
                rows.append(row)

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Project', 'Code', 'Client', 'Status', 'Owner', 'Planned Start',
                           'Planned End', 'Actual End', 'Days Variance', 'Completion %',
                           'Total Tasks', 'Completed Tasks', 'Overdue Tasks', 'Health']
                csv_rows = [[
                    r['name'], r['code'], r['client'], r['status'], r['owner'],
                    r['planned_start'], r['planned_end'], r['actual_end'],
                    r['days_variance'], r['completion_percentage'],
                    r['total_tasks'], r['completed_tasks'], r['overdue_tasks'], r['health']
                ] for r in rows]
                return _csv_response('project_health_summary.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"ProjectHealthReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Overdue Tasks Report
# ─────────────────────────────────────────────────────────────────────────────

class OverdueTasksReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            company = request.company
            today = timezone.now().date()
            tasks = scope_tasks_to_user(Task.objects.filter(company=company), request.user)
            tasks = apply_branch_scope(tasks, request)
            tasks = tasks.exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED, TaskStatus.ARCHIVED])
            tasks = tasks.filter(due_date__lt=today)

            # Filters
            project_id = request.query_params.get('project')
            if project_id:
                tasks = tasks.filter(project_id=project_id)
            employee_id = request.query_params.get('employee')
            if employee_id:
                tasks = tasks.filter(assignee_id=employee_id)
            dept_id = request.query_params.get('department')
            if dept_id:
                tasks = tasks.filter(assignee__department_id=dept_id)
            priority = request.query_params.get('priority')
            if priority:
                tasks = tasks.filter(priority=priority)

            rows = []
            for t in tasks.select_related('project', 'assignee', 'stage_instance').order_by('due_date'):
                days_overdue = (today - t.due_date).days if t.due_date else 0
                rows.append({
                    'id': str(t.id),
                    'task_code': t.task_code,
                    'title': t.title,
                    'project': t.project.name if t.project else '',
                    'project_id': str(t.project_id) if t.project_id else '',
                    'stage': t.stage_instance.name if t.stage_instance else '',
                    'assignee': t.assignee.full_name if t.assignee else '',
                    'assignee_id': str(t.assignee_id) if t.assignee_id else '',
                    'department': t.assignee.department.name if t.assignee and t.assignee.department else '',
                    'priority': t.priority,
                    'status': t.status,
                    'due_date': str(t.due_date),
                    'days_overdue': days_overdue,
                    'reschedule_count': t.reschedule_count,
                })

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Task Code', 'Title', 'Project', 'Stage', 'Assignee', 'Department',
                           'Priority', 'Status', 'Due Date', 'Days Overdue', 'Reschedule Count']
                csv_rows = [[
                    r['task_code'], r['title'], r['project'], r['stage'], r['assignee'],
                    r['department'], r['priority'], r['status'], r['due_date'],
                    r['days_overdue'], r['reschedule_count']
                ] for r in rows]
                return _csv_response('overdue_tasks_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"OverdueTasksReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Team Workload & Capacity Report
# ─────────────────────────────────────────────────────────────────────────────

class TeamWorkloadReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            company = request.company
            today = timezone.now().date()

            users_qs = User.objects.filter(company=company, is_active=True)
            dept_id = request.query_params.get('department')
            if dept_id:
                users_qs = users_qs.filter(department_id=dept_id)
            employee_id = request.query_params.get('employee')
            if employee_id:
                users_qs = users_qs.filter(id=employee_id)

            date_from, date_to = _date_range_from_params(request)

            rows = []
            for u in users_qs.select_related('department'):
                task_qs = scope_tasks_to_user(Task.objects.filter(company=company, assignee=u), request.user)
                task_qs = apply_branch_scope(task_qs, request)

                if date_from:
                    task_qs = task_qs.filter(planned_start_date__gte=date_from)
                if date_to:
                    task_qs = task_qs.filter(due_date__lte=date_to)

                total_assigned = task_qs.count()
                completed = task_qs.filter(status=TaskStatus.COMPLETED).count()
                in_progress = task_qs.filter(status=TaskStatus.IN_PROGRESS).count()
                overdue = task_qs.exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED]).filter(due_date__lt=today).count()
                on_hold = task_qs.filter(status=TaskStatus.ON_HOLD).count()
                cancelled = task_qs.filter(status=TaskStatus.CANCELLED).count()

                total_hours = task_qs.aggregate(s=Sum('total_actual_hours'))['s'] or 0
                estimated_hours = task_qs.aggregate(s=Sum('estimated_hours'))['s'] or 0

                completion_rate = round(completed * 100 / total_assigned, 1) if total_assigned > 0 else 0

                rows.append({
                    'user_id': str(u.id),
                    'name': u.full_name,
                    'email': u.email,
                    'department': u.department.name if u.department else '',
                    'role': u.role,
                    'total_assigned': total_assigned,
                    'completed': completed,
                    'in_progress': in_progress,
                    'overdue': overdue,
                    'on_hold': on_hold,
                    'cancelled': cancelled,
                    'total_actual_hours': float(total_hours),
                    'estimated_hours': float(estimated_hours),
                    'completion_rate': completion_rate,
                })

            rows.sort(key=lambda x: x['total_assigned'], reverse=True)

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Name', 'Email', 'Department', 'Role', 'Total Assigned', 'Completed',
                           'In Progress', 'Overdue', 'On Hold', 'Cancelled',
                           'Actual Hours', 'Estimated Hours', 'Completion Rate %']
                csv_rows = [[
                    r['name'], r['email'], r['department'], r['role'], r['total_assigned'],
                    r['completed'], r['in_progress'], r['overdue'], r['on_hold'], r['cancelled'],
                    r['total_actual_hours'], r['estimated_hours'], r['completion_rate']
                ] for r in rows]
                return _csv_response('team_workload_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"TeamWorkloadReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 5. Time Tracking Export  (Employee Time Report)
# ─────────────────────────────────────────────────────────────────────────────

class TimeTrackingReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            from apps.time_logs.models import TimeLog
            company = request.company

            logs = TimeLog.objects.filter(company=company)
            logs = apply_branch_scope(logs, request)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                logs = logs.filter(date_of_work__gte=date_from)
            if date_to:
                logs = logs.filter(date_of_work__lte=date_to)

            project_id = request.query_params.get('project')
            if project_id:
                logs = logs.filter(project_id=project_id)
            employee_id = request.query_params.get('employee')
            if employee_id:
                logs = logs.filter(user_id=employee_id)
            dept_id = request.query_params.get('department')
            if dept_id:
                logs = logs.filter(user__department_id=dept_id)

            rows = []
            for log in logs.select_related('user', 'project', 'user__department').order_by('-date_of_work'):
                rows.append({
                    'id': str(log.id),
                    'employee': log.user.full_name if log.user else '',
                    'employee_id': str(log.user_id) if log.user_id else '',
                    'department': log.user.department.name if log.user and log.user.department else '',
                    'project': log.project.name if log.project else '',
                    'project_id': str(log.project_id) if log.project_id else '',
                    'stage': log.stage or '',
                    'date_of_work': str(log.date_of_work),
                    'hours_spent': float(log.hours_spent or 0),
                    'category': log.category,
                    'task_status_at_log': log.task_status_at_log or '',
                    'notes': log.notes or '',
                })

            # Summary by employee
            from collections import defaultdict
            summary = defaultdict(lambda: {'task_time': 0, 'revision_time': 0, 'total': 0})
            for r in rows:
                emp = r['employee']
                h = r['hours_spent']
                summary[emp]['total'] += h
                cat = r['category']
                if 'revision' in cat:
                    summary[emp]['revision_time'] += h
                else:
                    summary[emp]['task_time'] += h

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Date', 'Employee', 'Department', 'Project', 'Stage',
                           'Hours Spent', 'Category', 'Task Status', 'Notes']
                csv_rows = [[
                    r['date_of_work'], r['employee'], r['department'], r['project'],
                    r['stage'], r['hours_spent'], r['category'], r['task_status_at_log'], r['notes']
                ] for r in rows]
                return _csv_response('time_tracking_export.csv', headers, csv_rows)

            return Response({
                'data': rows,
                'count': len(rows),
                'summary_by_employee': [
                    {'employee': emp, **vals}
                    for emp, vals in summary.items()
                ]
            })
        except Exception as e:
            logger.error(f"TimeTrackingReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 6. Revenue per Project  (Admin/Manager only)
# ─────────────────────────────────────────────────────────────────────────────

class RevenueProjectionReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            if not _is_admin_or_manager(request.user):
                return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

            company = request.company
            projects = scope_projects_to_user(Project.objects.filter(company=company), request.user)
            projects = apply_branch_scope(projects, request)

            status_filter = request.query_params.get('status')
            if status_filter:
                projects = projects.filter(status=status_filter)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                projects = projects.filter(created_at__date__gte=date_from)
            if date_to:
                projects = projects.filter(created_at__date__lte=date_to)

            rows = []
            for p in projects.select_related('owner').order_by('-created_at'):
                total_hours = Task.objects.filter(project=p).aggregate(s=Sum('total_actual_hours'))['s'] or 0
                estimated_hours = Task.objects.filter(project=p).aggregate(s=Sum('estimated_hours'))['s'] or 0
                revenue = float(p.estimated_revenue or 0) if hasattr(p, 'estimated_revenue') else 0
                rows.append({
                    'id': str(p.id),
                    'name': p.name,
                    'code': p.code,
                    'client': p.client_name,
                    'status': p.status,
                    'owner': p.owner.full_name if p.owner else '',
                    'estimated_revenue': revenue,
                    'total_actual_hours': float(total_hours),
                    'estimated_hours': float(estimated_hours),
                    'completion_percentage': float(p.completion_percentage or 0),
                    'planned_end': str(p.planned_end_date) if p.planned_end_date else '',
                })

            total_revenue = sum(r['estimated_revenue'] for r in rows)
            total_hours_all = sum(r['total_actual_hours'] for r in rows)

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Project', 'Code', 'Client', 'Status', 'Owner',
                           'Estimated Revenue', 'Actual Hours', 'Estimated Hours', 'Completion %', 'Planned End']
                csv_rows = [[
                    r['name'], r['code'], r['client'], r['status'], r['owner'],
                    r['estimated_revenue'], r['total_actual_hours'], r['estimated_hours'],
                    r['completion_percentage'], r['planned_end']
                ] for r in rows]
                return _csv_response('revenue_projection.csv', headers, csv_rows)

            return Response({
                'data': rows,
                'count': len(rows),
                'total_estimated_revenue': total_revenue,
                'total_actual_hours': total_hours_all,
            })
        except Exception as e:
            logger.error(f"RevenueProjectionReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 7. Task Completion Report
# ─────────────────────────────────────────────────────────────────────────────

class TaskCompletionReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            company = request.company
            tasks = scope_tasks_to_user(Task.objects.filter(company=company, status=TaskStatus.COMPLETED), request.user)
            tasks = apply_branch_scope(tasks, request)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                tasks = tasks.filter(completion_date__date__gte=date_from)
            if date_to:
                tasks = tasks.filter(completion_date__date__lte=date_to)

            project_id = request.query_params.get('project')
            if project_id:
                tasks = tasks.filter(project_id=project_id)
            employee_id = request.query_params.get('employee')
            if employee_id:
                tasks = tasks.filter(assignee_id=employee_id)
            dept_id = request.query_params.get('department')
            if dept_id:
                tasks = tasks.filter(assignee__department_id=dept_id)
            priority = request.query_params.get('priority')
            if priority:
                tasks = tasks.filter(priority=priority)

            rows = []
            for t in tasks.select_related('project', 'assignee', 'stage_instance', 'completed_by').order_by('-completion_date'):
                duration = None
                if t.planned_start_date and t.completion_date:
                    duration = (t.completion_date.date() - t.planned_start_date).days
                on_time = None
                if t.due_date and t.completion_date:
                    on_time = t.completion_date.date() <= t.due_date

                rows.append({
                    'id': str(t.id),
                    'task_code': t.task_code,
                    'title': t.title,
                    'project': t.project.name if t.project else '',
                    'project_id': str(t.project_id) if t.project_id else '',
                    'stage': t.stage_instance.name if t.stage_instance else '',
                    'assignee': t.assignee.full_name if t.assignee else '',
                    'department': t.assignee.department.name if t.assignee and t.assignee.department else '',
                    'priority': t.priority,
                    'planned_start': str(t.planned_start_date) if t.planned_start_date else '',
                    'due_date': str(t.due_date) if t.due_date else '',
                    'completion_date': str(t.completion_date.date()) if t.completion_date else '',
                    'duration_days': duration,
                    'on_time': on_time,
                    'revision_count': t.revision_count,
                    'reschedule_count': t.reschedule_count,
                    'total_actual_hours': float(t.total_actual_hours or 0),
                })

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Task Code', 'Title', 'Project', 'Stage', 'Assignee', 'Department',
                           'Priority', 'Planned Start', 'Due Date', 'Completion Date',
                           'Duration (Days)', 'On Time', 'Revisions', 'Reschedules', 'Actual Hours']
                csv_rows = [[
                    r['task_code'], r['title'], r['project'], r['stage'], r['assignee'],
                    r['department'], r['priority'], r['planned_start'], r['due_date'],
                    r['completion_date'], r['duration_days'], r['on_time'],
                    r['revision_count'], r['reschedule_count'], r['total_actual_hours']
                ] for r in rows]
                return _csv_response('task_completion_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"TaskCompletionReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 8. Rescheduled Tasks Report
# ─────────────────────────────────────────────────────────────────────────────

class RescheduledTasksReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            company = request.company
            tasks = scope_tasks_to_user(Task.objects.filter(company=company, reschedule_count__gt=0), request.user)
            tasks = apply_branch_scope(tasks, request)

            project_id = request.query_params.get('project')
            if project_id:
                tasks = tasks.filter(project_id=project_id)
            employee_id = request.query_params.get('employee')
            if employee_id:
                tasks = tasks.filter(assignee_id=employee_id)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                tasks = tasks.filter(updated_at__date__gte=date_from)
            if date_to:
                tasks = tasks.filter(updated_at__date__lte=date_to)

            rows = []
            for t in tasks.select_related('project', 'assignee', 'stage_instance').order_by('-reschedule_count'):
                rows.append({
                    'id': str(t.id),
                    'task_code': t.task_code,
                    'title': t.title,
                    'project': t.project.name if t.project else '',
                    'stage': t.stage_instance.name if t.stage_instance else '',
                    'assignee': t.assignee.full_name if t.assignee else '',
                    'department': t.assignee.department.name if t.assignee and t.assignee.department else '',
                    'original_due_date': str(t.due_date) if t.due_date else '',
                    'rescheduled_to': str(t.reschedule_date) if t.reschedule_date else '',
                    'reschedule_count': t.reschedule_count,
                    'reschedule_comment': t.reschedule_comment or '',
                    'status': t.status,
                })

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Task Code', 'Title', 'Project', 'Stage', 'Assignee', 'Department',
                           'Original Due Date', 'Rescheduled To', 'Reschedule Count', 'Reason', 'Status']
                csv_rows = [[
                    r['task_code'], r['title'], r['project'], r['stage'], r['assignee'],
                    r['department'], r['original_due_date'], r['rescheduled_to'],
                    r['reschedule_count'], r['reschedule_comment'], r['status']
                ] for r in rows]
                return _csv_response('rescheduled_tasks_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"RescheduledTasksReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 9. Stage Performance Report
# ─────────────────────────────────────────────────────────────────────────────

class StagePerformanceReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            company = request.company
            today = timezone.now().date()
            stages = StageInstance.objects.filter(company=company)
            stages = apply_branch_scope(stages, request)

            project_id = request.query_params.get('project')
            if project_id:
                stages = stages.filter(project_id=project_id)

            rows = []
            for s in stages.select_related('project').order_by('project__name', 'order'):
                tasks_in_stage = scope_tasks_to_user(Task.objects.filter(company=company, stage_instance=s), request.user)
                total_tasks = tasks_in_stage.count()
                completed_tasks = tasks_in_stage.filter(status=TaskStatus.COMPLETED).count()
                overdue_tasks = tasks_in_stage.exclude(
                    status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED]
                ).filter(due_date__lt=today).count()
                total_hours = tasks_in_stage.aggregate(s=Sum('total_actual_hours'))['s'] or 0
                estimated_hours = tasks_in_stage.aggregate(s=Sum('estimated_hours'))['s'] or 0

                planned_duration = None
                actual_duration = None
                if s.planned_start_date and s.planned_end_date:
                    planned_duration = (s.planned_end_date - s.planned_start_date).days
                if s.actual_start_date and s.actual_end_date:
                    actual_duration = (s.actual_end_date - s.actual_start_date).days
                elif s.actual_start_date:
                    actual_duration = (today - s.actual_start_date).days

                rows.append({
                    'stage_id': str(s.id),
                    'stage_name': s.name,
                    'project': s.project.name if s.project else '',
                    'project_id': str(s.project_id) if s.project_id else '',
                    'status': s.status,
                    'order': s.order,
                    'planned_start': str(s.planned_start_date) if s.planned_start_date else '',
                    'planned_end': str(s.planned_end_date) if s.planned_end_date else '',
                    'actual_start': str(s.actual_start_date) if s.actual_start_date else '',
                    'actual_end': str(s.actual_end_date) if s.actual_end_date else '',
                    'planned_duration_days': planned_duration,
                    'actual_duration_days': actual_duration,
                    'variance_days': (actual_duration - planned_duration) if (actual_duration is not None and planned_duration is not None) else None,
                    'completion_percentage': float(s.completion_percentage or 0),
                    'total_tasks': total_tasks,
                    'completed_tasks': completed_tasks,
                    'overdue_tasks': overdue_tasks,
                    'total_actual_hours': float(total_hours),
                    'estimated_hours': float(estimated_hours),
                })

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Stage', 'Project', 'Status', 'Planned Start', 'Planned End',
                           'Actual Start', 'Actual End', 'Planned Days', 'Actual Days', 'Variance',
                           'Completion %', 'Total Tasks', 'Completed', 'Overdue', 'Actual Hrs', 'Est Hrs']
                csv_rows = [[
                    r['stage_name'], r['project'], r['status'],
                    r['planned_start'], r['planned_end'], r['actual_start'], r['actual_end'],
                    r['planned_duration_days'], r['actual_duration_days'], r['variance_days'],
                    r['completion_percentage'], r['total_tasks'], r['completed_tasks'],
                    r['overdue_tasks'], r['total_actual_hours'], r['estimated_hours']
                ] for r in rows]
                return _csv_response('stage_performance_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"StagePerformanceReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 10. Employee Productivity Report
# ─────────────────────────────────────────────────────────────────────────────

class EmployeeProductivityReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            company = request.company
            today = timezone.now().date()

            users_qs = User.objects.filter(company=company, is_active=True)
            dept_id = request.query_params.get('department')
            if dept_id:
                users_qs = users_qs.filter(department_id=dept_id)
            employee_id = request.query_params.get('employee')
            if employee_id:
                users_qs = users_qs.filter(id=employee_id)

            date_from, date_to = _date_range_from_params(request)

            rows = []
            for u in users_qs.select_related('department'):
                task_qs = scope_tasks_to_user(Task.objects.filter(company=company, assignee=u), request.user)
                task_qs = apply_branch_scope(task_qs, request)

                if date_from:
                    task_qs = task_qs.filter(planned_start_date__gte=date_from)
                if date_to:
                    task_qs = task_qs.filter(due_date__lte=date_to)

                total_assigned = task_qs.count()
                completed = task_qs.filter(status=TaskStatus.COMPLETED).count()
                on_time = task_qs.filter(
                    status=TaskStatus.COMPLETED,
                    completion_date__date__lte=F('due_date')
                ).count()
                overdue = task_qs.exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED]).filter(due_date__lt=today).count()
                avg_revisions = task_qs.aggregate(a=Avg('revision_count'))['a'] or 0
                avg_reschedules = task_qs.aggregate(a=Avg('reschedule_count'))['a'] or 0
                total_hours = task_qs.aggregate(s=Sum('total_actual_hours'))['s'] or 0

                productivity_rate = round(completed * 100 / total_assigned, 1) if total_assigned > 0 else 0
                on_time_rate = round(on_time * 100 / completed, 1) if completed > 0 else 0

                rows.append({
                    'user_id': str(u.id),
                    'name': u.full_name,
                    'email': u.email,
                    'department': u.department.name if u.department else '',
                    'role': u.role,
                    'total_assigned': total_assigned,
                    'completed': completed,
                    'on_time': on_time,
                    'overdue': overdue,
                    'productivity_rate': productivity_rate,
                    'on_time_rate': on_time_rate,
                    'avg_revisions': round(float(avg_revisions), 2),
                    'avg_reschedules': round(float(avg_reschedules), 2),
                    'total_actual_hours': float(total_hours),
                })

            rows.sort(key=lambda x: x['productivity_rate'], reverse=True)

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Name', 'Email', 'Department', 'Role', 'Total Assigned',
                           'Completed', 'On Time', 'Overdue', 'Productivity %', 'On Time %',
                           'Avg Revisions', 'Avg Reschedules', 'Total Hours']
                csv_rows = [[
                    r['name'], r['email'], r['department'], r['role'], r['total_assigned'],
                    r['completed'], r['on_time'], r['overdue'], r['productivity_rate'],
                    r['on_time_rate'], r['avg_revisions'], r['avg_reschedules'], r['total_actual_hours']
                ] for r in rows]
                return _csv_response('employee_productivity_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"EmployeeProductivityReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 11. Single Project Detailed Summary Report
# ─────────────────────────────────────────────────────────────────────────────

class SingleProjectSummaryReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request, project_id):
        try:
            company = request.company
            today = timezone.now().date()
            project = Project.objects.filter(company=company, id=project_id).first()
            if not project or not user_can_access_project(request.user, project):
                return Response({'detail': 'Project not found.'}, status=status.HTTP_404_NOT_FOUND)

            terminal_statuses = [TaskStatus.COMPLETED, TaskStatus.CANCELLED]
            tasks = scope_tasks_to_user(Task.objects.filter(company=company, project=project), request.user)

            total_tasks = tasks.count()
            completed_tasks = tasks.filter(status=TaskStatus.COMPLETED).count()
            in_progress_tasks = tasks.filter(status=TaskStatus.IN_PROGRESS).count()
            overdue_tasks = tasks.exclude(status__in=terminal_statuses).filter(due_date__lt=today).count()
            on_hold_tasks = tasks.filter(status=TaskStatus.ON_HOLD).count()
            cancelled_tasks = tasks.filter(status=TaskStatus.CANCELLED).count()

            total_actual_hours = tasks.aggregate(s=Sum('total_actual_hours'))['s'] or 0
            estimated_hours = tasks.aggregate(s=Sum('estimated_hours'))['s'] or 0

            planned_end = project.planned_end_date
            actual_end = project.actual_end_date
            days_variance = None
            if planned_end and actual_end:
                days_variance = (actual_end - planned_end).days
            elif planned_end and project.status not in [ProjectStatus.COMPLETED, ProjectStatus.CANCELLED]:
                days_variance = (today - planned_end).days if today > planned_end else 0

            if project.status in [ProjectStatus.CANCELLED, ProjectStatus.ARCHIVED]:
                health = 'Cancelled/Archived'
            elif overdue_tasks > 0:
                health = 'At Risk'
            elif planned_end and today > planned_end and project.status != ProjectStatus.COMPLETED:
                health = 'Delayed'
            else:
                health = 'On Track'

            stages_data = []
            stages = StageInstance.objects.filter(company=company, project=project).order_by('order')
            for s in stages:
                s_tasks = tasks.filter(stage_instance=s)
                s_total = s_tasks.count()
                s_completed = s_tasks.filter(status=TaskStatus.COMPLETED).count()
                s_overdue = s_tasks.exclude(status__in=terminal_statuses).filter(due_date__lt=today).count()

                planned_dur = (s.planned_end_date - s.planned_start_date).days if (s.planned_start_date and s.planned_end_date) else None
                actual_dur = (s.actual_end_date - s.actual_start_date).days if (s.actual_start_date and s.actual_end_date) else ((today - s.actual_start_date).days if s.actual_start_date else None)

                stages_data.append({
                    'id': str(s.id),
                    'name': s.name,
                    'order': s.order,
                    'status': s.status,
                    'planned_start': str(s.planned_start_date) if s.planned_start_date else '',
                    'planned_end': str(s.planned_end_date) if s.planned_end_date else '',
                    'actual_start': str(s.actual_start_date) if s.actual_start_date else '',
                    'actual_end': str(s.actual_end_date) if s.actual_end_date else '',
                    'planned_duration_days': planned_dur,
                    'actual_duration_days': actual_dur,
                    'variance_days': (actual_dur - planned_dur) if (actual_dur is not None and planned_dur is not None) else None,
                    'completion_percentage': float(s.completion_percentage or 0),
                    'total_tasks': s_total,
                    'completed_tasks': s_completed,
                    'overdue_tasks': s_overdue,
                })

            recent_tasks_data = []
            for t in tasks.select_related('assignee', 'stage_instance').order_by('-updated_at')[:15]:
                recent_tasks_data.append({
                    'id': str(t.id),
                    'task_code': t.task_code,
                    'title': t.title,
                    'stage': t.stage_instance.name if t.stage_instance else '',
                    'assignee': t.assignee.full_name if t.assignee else 'Unassigned',
                    'status': t.status,
                    'priority': t.priority,
                    'due_date': str(t.due_date) if t.due_date else '',
                    'hours_spent': float(t.total_actual_hours or 0),
                })

            project_dict = {
                'id': str(project.id),
                'name': project.name,
                'code': project.code,
                'client': project.client_name,
                'status': project.status,
                'priority': getattr(project, 'priority', ''),
                'owner': project.owner.full_name if project.owner else '',
                'owner_email': project.owner.email if project.owner else '',
                'planned_start': str(project.planned_start_date) if project.planned_start_date else '',
                'planned_end': str(planned_end) if planned_end else '',
                'actual_end': str(actual_end) if actual_end else '',
                'days_variance': days_variance,
                'completion_percentage': float(project.completion_percentage or 0),
                'health': health,
                'description': project.description or '',
            }
            if _is_admin_or_manager(request.user):
                project_dict['estimated_revenue'] = float(project.estimated_revenue or 0) if hasattr(project, 'estimated_revenue') else 0

            return Response({
                'project': project_dict,
                'metrics': {
                    'total_tasks': total_tasks,
                    'completed_tasks': completed_tasks,
                    'in_progress_tasks': in_progress_tasks,
                    'overdue_tasks': overdue_tasks,
                    'on_hold_tasks': on_hold_tasks,
                    'cancelled_tasks': cancelled_tasks,
                    'total_actual_hours': float(total_actual_hours),
                    'estimated_hours': float(estimated_hours),
                },
                'stages': stages_data,
                'tasks': recent_tasks_data
            })
        except Exception as e:
            logger.error(f"SingleProjectSummaryReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 12. Follow-Up Summary Report
# ─────────────────────────────────────────────────────────────────────────────

class FollowUpReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            from apps.follow_ups.models import FollowUp
            company = request.company
            today = timezone.now().date()
            follow_ups = FollowUp.objects.filter(company=company)
            follow_ups = apply_branch_scope(follow_ups, request)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                follow_ups = follow_ups.filter(due_date__gte=date_from)
            if date_to:
                follow_ups = follow_ups.filter(due_date__lte=date_to)

            employee_id = request.query_params.get('employee')
            if employee_id:
                follow_ups = follow_ups.filter(assignee_id=employee_id)
            dept_id = request.query_params.get('department')
            if dept_id:
                follow_ups = follow_ups.filter(assignee__department_id=dept_id)
            status_filter = request.query_params.get('status')
            if status_filter:
                follow_ups = follow_ups.filter(status=status_filter)

            rows = []
            for f in follow_ups.select_related('assignee', 'assignee__department').order_by('-due_date'):
                rows.append({
                    'id': str(f.id),
                    'follow_up_code': f.follow_up_code,
                    'title': f.title,
                    'linked_object_type': f.linked_object_type,
                    'assignee': f.assignee.full_name if f.assignee else '',
                    'department': f.assignee.department.name if f.assignee and f.assignee.department else '',
                    'priority': f.priority,
                    'status': f.status,
                    'due_date': str(f.due_date) if f.due_date else '',
                    'reschedule_count': f.reschedule_count,
                    'total_actual_hours': float(f.total_actual_hours or 0),
                })

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Code', 'Title', 'Linked Type', 'Assignee', 'Department',
                           'Priority', 'Status', 'Due Date', 'Reschedule Count', 'Actual Hours']
                csv_rows = [[
                    r['follow_up_code'], r['title'], r['linked_object_type'], r['assignee'],
                    r['department'], r['priority'], r['status'], r['due_date'],
                    r['reschedule_count'], r['total_actual_hours']
                ] for r in rows]
                return _csv_response('followup_summary_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"FollowUpReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 13. Review & Turnaround Report
# ─────────────────────────────────────────────────────────────────────────────

class ReviewTurnaroundReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            from apps.reviews.models import Review
            company = request.company
            reviews = Review.objects.filter(company=company)
            reviews = apply_branch_scope(reviews, request)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                reviews = reviews.filter(created_at__date__gte=date_from)
            if date_to:
                reviews = reviews.filter(created_at__date__lte=date_to)

            employee_id = request.query_params.get('employee')
            if employee_id:
                reviews = reviews.filter(review_requested_by_id=employee_id)
            dept_id = request.query_params.get('department')
            if dept_id:
                reviews = reviews.filter(review_requested_by__department_id=dept_id)

            rows = []
            for r in reviews.select_related('task', 'reviewer', 'review_requested_by').order_by('-created_at'):
                turnaround_hrs = round(r.time_taken_minutes / 60.0, 1) if r.time_taken_minutes else 0.0
                rows.append({
                    'id': str(r.id),
                    'review_code': r.review_code,
                    'task_code': r.task.task_code if r.task else '',
                    'task_title': r.task.title if r.task else '',
                    'reviewer': r.reviewer.full_name if r.reviewer else '',
                    'submitted_by': r.review_requested_by.full_name if r.review_requested_by else '',
                    'status': r.status,
                    'outcome': r.outcome,
                    'round_number': r.round_number,
                    'turnaround_hours': turnaround_hrs,
                    'quality_score': float(r.quality_score) if r.quality_score else None,
                })

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Review Code', 'Task Code', 'Task Title', 'Reviewer', 'Submitted By',
                           'Status', 'Outcome', 'Round Number', 'Turnaround Hrs', 'Quality Score']
                csv_rows = [[
                    r['review_code'], r['task_code'], r['task_title'], r['reviewer'],
                    r['submitted_by'], r['status'], r['outcome'], r['round_number'],
                    r['turnaround_hours'], r['quality_score'] or ''
                ] for r in rows]
                return _csv_response('review_turnaround_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"ReviewTurnaroundReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


# ─────────────────────────────────────────────────────────────────────────────
# 14. Audit Trail Report (Admin Only)
# ─────────────────────────────────────────────────────────────────────────────

class AuditTrailReportAPIView(APIView):
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'reports'

    def get(self, request):
        try:
            if not _is_admin_or_manager(request.user):
                return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

            from apps.activity_log.models import AuditEntry
            company = request.company
            entries = AuditEntry.objects.filter(company=company)

            date_from, date_to = _date_range_from_params(request)
            if date_from:
                entries = entries.filter(created_at__date__gte=date_from)
            if date_to:
                entries = entries.filter(created_at__date__lte=date_to)

            employee_id = request.query_params.get('employee')
            if employee_id:
                entries = entries.filter(actor_id=employee_id)

            rows = []
            for e in entries.select_related('actor').order_by('-created_at')[:500]:
                rows.append({
                    'id': str(e.id),
                    'actor_name': e.actor.full_name if e.actor else '',
                    'action': e.action,
                    'object_type': e.object_type,
                    'object_repr': e.object_repr,
                    'field_changed': e.field_changed or '',
                    'ip_address': e.ip_address or '',
                    'created_at': e.created_at.strftime('%Y-%m-%d %H:%M:%S'),
                })

            export = request.query_params.get('format', 'json')
            if export == 'csv':
                headers = ['Actor', 'Action', 'Object Type', 'Object Description', 'Field Changed', 'IP Address', 'Timestamp']
                csv_rows = [[
                    r['actor_name'], r['action'], r['object_type'], r['object_repr'],
                    r['field_changed'], r['ip_address'], r['created_at']
                ] for r in rows]
                return _csv_response('audit_trail_report.csv', headers, csv_rows)

            return Response({'data': rows, 'count': len(rows)})
        except Exception as e:
            logger.error(f"AuditTrailReport error: {e}")
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)


