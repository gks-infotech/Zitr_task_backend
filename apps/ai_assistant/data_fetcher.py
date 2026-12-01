"""
data_fetcher.py - ORM query layer for the AI Assistant.
All queries are scoped to the user's company and project membership.
"""
from django.db.models import Avg, Count, Q
from django.utils import timezone

from apps.activity_log.models import AuditEntry
from apps.follow_ups.models import FollowUp
from apps.projects.models import Project, StageInstance
from apps.projects.selectors import (
    accessible_project_ids_for_user,
    scope_follow_ups_to_user,
    scope_projects_to_user,
    scope_tasks_to_user,
)
from apps.tasks.models import Task
from apps.users.models import User


def _scoped_projects(company, user, branch=None):
    qs = scope_projects_to_user(Project.objects.filter(company=company), user)
    if branch:
        qs = qs.filter(branch=branch)
    return qs


def _scoped_tasks(company, user, branch=None):
    qs = scope_tasks_to_user(Task.objects.filter(company=company), user)
    if branch:
        qs = qs.filter(branch=branch)
    return qs


def get_delayed_projects(company, branch=None, user=None):
    """Projects past their planned_end_date that are not completed/archived."""
    today = timezone.now().date()
    qs = _scoped_projects(company, user, branch).filter(
        planned_end_date__lt=today,
    ).exclude(status__in=["completed", "archived", "cancelled"])
    return list(qs.values(
        "id", "name", "code", "status", "completion_percentage",
        "planned_end_date", "priority", "owner__full_name"
    )[:10])


def get_overloaded_team(company, branch=None, threshold=8, user=None):
    """Users with the most open (non-completed) tasks on accessible projects."""
    qs = _scoped_tasks(company, user, branch).exclude(
        status__in=["completed", "cancelled", "archived"]
    )
    result = (
        qs.values("assignee__full_name", "assignee__id")
        .annotate(task_count=Count("id"))
        .order_by("-task_count")[:10]
    )
    return [
        {
            "user": r["assignee__full_name"],
            "task_count": r["task_count"],
            "overloaded": r["task_count"] >= threshold,
        }
        for r in result
    ]


def get_project_status(company, project_name, branch=None, user=None):
    """Get the status, stages, and progress of a specific project by name."""
    qs = _scoped_projects(company, user, branch)
    if project_name:
        qs = qs.filter(name__icontains=project_name)

    project = qs.first()
    if not project:
        return None

    stages = list(StageInstance.objects.filter(project=project).values(
        "name", "status", "completion_percentage", "planned_end_date"
    ).order_by("order"))

    open_tasks = Task.objects.filter(project=project).exclude(
        status__in=["completed", "cancelled", "archived"]
    ).count()
    overdue_tasks = Task.objects.filter(
        project=project,
        due_date__lt=timezone.now().date()
    ).exclude(status__in=["completed", "cancelled", "archived"]).count()

    return {
        "id": str(project.id),
        "name": project.name,
        "code": project.code,
        "status": project.status,
        "completion_percentage": float(project.completion_percentage),
        "planned_end_date": str(project.planned_end_date) if project.planned_end_date else None,
        "owner": project.owner.full_name if project.owner else None,
        "priority": project.priority,
        "stages": stages,
        "open_tasks": open_tasks,
        "overdue_tasks": overdue_tasks,
    }


def get_overdue_tasks(company, branch=None, user=None):
    """All overdue tasks (due_date < today, not completed) on accessible projects."""
    today = timezone.now().date()
    qs = _scoped_tasks(company, user, branch).filter(
        due_date__lt=today,
    ).exclude(status__in=["completed", "cancelled", "archived"])
    return list(qs.select_related("assignee", "project").values(
        "id", "title", "task_code", "status", "priority",
        "due_date", "assignee__full_name", "project__name",
        "completion_percentage"
    ).order_by("due_date")[:20])


def get_upcoming_followups(company, branch=None, days_ahead=7, user=None):
    """Follow-ups due within the next N days on accessible projects."""
    today = timezone.now().date()
    end = today + timezone.timedelta(days=days_ahead)
    qs = FollowUp.objects.filter(
        company=company,
        due_date__gte=today,
        due_date__lte=end,
    ).exclude(status__in=["completed", "cancelled"])
    if user is not None:
        qs = scope_follow_ups_to_user(qs, user)
    if branch:
        qs = qs.filter(branch=branch)
    return list(qs.values(
        "id", "follow_up_code", "title", "due_date", "status",
        "priority", "assignee__full_name"
    ).order_by("due_date")[:15])


def get_pending_reviews(company, branch=None, user=None):
    """Tasks that are currently under review on accessible projects."""
    qs = _scoped_tasks(company, user, branch).filter(status="under_review")
    return list(qs.values(
        "id", "title", "task_code", "project__name",
        "reviewer__full_name", "assignee__full_name", "due_date"
    ).order_by("due_date")[:15])


def get_team_workload(company, branch=None, user=None):
    """Task count per team member across accessible projects."""
    qs = _scoped_tasks(company, user, branch).exclude(
        status__in=["completed", "cancelled", "archived"]
    )
    result = (
        qs.values("assignee__full_name", "assignee__id")
        .annotate(
            open_tasks=Count("id"),
            overdue=Count("id", filter=Q(due_date__lt=timezone.now().date())),
        )
        .order_by("-open_tasks")[:15]
    )
    return [
        {
            "user": r["assignee__full_name"],
            "open_tasks": r["open_tasks"],
            "overdue_tasks": r["overdue"],
        }
        for r in result
    ]


def get_activity_summary(company, branch=None, days=7, user=None):
    """Recent activity log entries for the last N days on accessible projects."""
    since = timezone.now() - timezone.timedelta(days=days)
    qs = AuditEntry.objects.filter(
        company=company,
        created_at__gte=since,
    ).select_related("actor")
    if user is not None:
        project_ids = [str(pid) for pid in accessible_project_ids_for_user(user)]
        qs = qs.filter(
            Q(object_type="Project", object_id__in=project_ids)
            | Q(parent_project_id__in=project_ids)
        )
    if branch:
        qs = qs.filter(branch=branch)
    result = list(qs.values(
        "action", "object_type", "object_repr", "actor__full_name", "created_at"
    ).order_by("-created_at")[:20])
    return result


def get_project_progress(company, branch=None, user=None):
    """Completion percentage of accessible active projects."""
    qs = _scoped_projects(company, user, branch).exclude(
        status__in=["archived", "cancelled"]
    )
    return list(qs.values(
        "name", "code", "status", "completion_percentage", "planned_end_date"
    ).order_by("-completion_percentage")[:20])
