"""
DRF mixins that enforce project membership on list + detail querysets.

Subclasses set ``project_access_lookup`` to the ORM path from the model to Project
(e.g. ``'project'``, ``'task__project'``). Detail/action views that previously used
``Model.objects.all()`` should include this mixin so out-of-scope PKs resolve to 404.

Task/subtask views should use TaskAccessQuerysetMixin / SubtaskAccessQuerysetMixin
so assignees (who may not be on project.team_members) can retrieve their work.
"""
from apps.projects.selectors import (
    filter_queryset_by_project_access,
    scope_subtasks_to_user,
    scope_tasks_to_user,
)


def _authenticated_user(request):
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    return user


def _maybe_filter_company(qs, user, enabled=True):
    if (
        enabled
        and hasattr(qs.model, 'company_id')
        and getattr(user, 'company_id', None)
    ):
        return qs.filter(company=user.company)
    return qs


class ProjectAccessQuerysetMixin:
    """
    Apply company + membership scoping to get_queryset.

    Expects ``queryset`` / super().get_queryset() as the base. Does not replace
    BranchScopedMixin (branch checks still run on get_object / list filters).
    """

    project_access_lookup = 'project'
    project_access_company_filter = True

    def get_queryset(self):
        qs = super().get_queryset()
        user = _authenticated_user(self.request)
        if not user:
            return qs.none()
        qs = _maybe_filter_company(
            qs, user, getattr(self, 'project_access_company_filter', True)
        )
        return filter_queryset_by_project_access(
            qs, user, project_lookup=getattr(self, 'project_access_lookup', 'project')
        )


class TaskAccessQuerysetMixin:
    """
    Company + assignee-aware task scoping (membership OR assignee/reviewer).

    Use on Task detail/action views so list and retrieve stay aligned.
    """

    project_access_company_filter = True

    def get_queryset(self):
        qs = super().get_queryset()
        user = _authenticated_user(self.request)
        if not user:
            return qs.none()
        qs = _maybe_filter_company(
            qs, user, getattr(self, 'project_access_company_filter', True)
        )
        return scope_tasks_to_user(qs, user)


class SubtaskAccessQuerysetMixin:
    """
    Company + assignee-aware subtask scoping (membership OR subtask assignee).

    Use on Subtask detail/action views so list and retrieve stay aligned.
    """

    project_access_company_filter = True

    def get_queryset(self):
        qs = super().get_queryset()
        user = _authenticated_user(self.request)
        if not user:
            return qs.none()
        qs = _maybe_filter_company(
            qs, user, getattr(self, 'project_access_company_filter', True)
        )
        return scope_subtasks_to_user(qs, user)


class TaskRelatedAccessQuerysetMixin:
    """
    Scope models linked to Task (checklists, checklist items) via related task access.

    Set ``related_task_lookup`` to the ORM path to Task
    (e.g. ``'task'``, ``'task_checklist__task'``).
    """

    related_task_lookup = 'task'
    project_access_company_filter = True

    def get_queryset(self):
        from apps.tasks.models import Task

        qs = super().get_queryset()
        user = _authenticated_user(self.request)
        if not user:
            return qs.none()
        qs = _maybe_filter_company(
            qs, user, getattr(self, 'project_access_company_filter', True)
        )
        task_qs = Task.objects.all()
        if getattr(user, 'company_id', None):
            task_qs = task_qs.filter(company=user.company)
        task_qs = scope_tasks_to_user(task_qs, user)
        lookup = getattr(self, 'related_task_lookup', 'task')
        return qs.filter(**{f'{lookup}__in': task_qs}).distinct()
