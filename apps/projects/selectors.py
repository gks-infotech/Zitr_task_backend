"""
Shared project query helpers so dashboard metrics and the project listing
apply identical visibility and "active" rules.

Access policy (locked):
- Admin / Django superuser: all company projects (caller still company-filters).
- Project READ visibility: owner / team_members OR assigned to any task/subtask
  on the project (implied access).
- Project WRITE (edit/archive/team): membership or company-wide only
  (use user_is_project_member / user_can_manage_project).
- Tasks/subtasks: membership OR assignee (and task secondary_assignee/reviewer).
- Other related records (docs, etc.) use the membership gate unless noted.
"""
from django.db.models import Q

from apps.users.models import COMPANY_WIDE_PROJECT_ROLES

from .models import ACTIVE_PROJECT_STATUSES


def user_has_company_wide_project_access(user) -> bool:
    """Admins (and Django superusers) see all projects in the company."""
    if getattr(user, 'is_superuser', False):
        return True
    return getattr(user, 'role', None) in COMPANY_WIDE_PROJECT_ROLES


def project_membership_q(user) -> Q:
    """Projects the user owns or is listed on as a team member."""
    return Q(owner=user) | Q(team_members=user)


def project_assignment_q(user) -> Q:
    """Projects where the user is assigned on a task or subtask (implied access)."""
    return (
        Q(tasks__assignee=user)
        | Q(tasks__secondary_assignee=user)
        | Q(tasks__reviewer=user)
        | Q(tasks__subtasks__assignee=user)
    )


def user_is_project_member(user, project) -> bool:
    """True if user is owner or explicit team member (not merely task-assigned)."""
    if not user or not getattr(user, 'is_authenticated', False) or not project:
        return False
    if user_has_company_wide_project_access(user):
        return True
    if getattr(project, 'owner_id', None) == getattr(user, 'id', None):
        return True
    return project.team_members.filter(pk=user.pk).exists()


def user_can_manage_project(user, project) -> bool:
    """True if user may mutate project settings / team / archive."""
    return user_is_project_member(user, project)


def user_can_access_project(user, project) -> bool:
    """True if user may read this project (membership or task/subtask assignment)."""
    if not user or not getattr(user, 'is_authenticated', False) or not project:
        return False
    if user_is_project_member(user, project):
        return True
    from apps.tasks.models import Subtask, Task

    if Task.objects.filter(project=project).filter(
        Q(assignee=user) | Q(secondary_assignee=user) | Q(reviewer=user)
    ).exists():
        return True
    return Subtask.objects.filter(task__project=project, assignee=user).exists()


def scope_projects_to_user(qs, user):
    """
    Restrict project visibility by role, membership, or task/subtask assignment.

    - Admin / superuser: all company projects (caller already company-filters).
    - Everyone else: projects they own, belong to as team_members, OR where they
      are assigned on a task/subtask (implied read access).
    """
    if user_has_company_wide_project_access(user):
        return qs
    return qs.filter(project_membership_q(user) | project_assignment_q(user)).distinct()


def scope_stage_instances_to_user(qs, user):
    """Same membership rules as projects, applied via stage.project."""
    return filter_queryset_by_project_access(qs, user, project_lookup='project')


def filter_queryset_by_project_access(qs, user, project_lookup='project'):
    """
    Restrict a queryset of project-linked rows to projects the user can access.

    ``project_lookup`` is the ORM path from each row to Project, e.g.:
      - 'project'           (Task, Document, StageInstance)
      - 'task__project'     (Subtask, Review, TimeLog via task)
      - '' / None           (queryset is already Project)

    Admins/superusers are unchanged (caller should still company-filter).
    """
    if user_has_company_wide_project_access(user):
        return qs
    if not project_lookup:
        return qs.filter(project_membership_q(user)).distinct()
    owner_key = f'{project_lookup}__owner'
    members_key = f'{project_lookup}__team_members'
    return qs.filter(Q(**{owner_key: user}) | Q(**{members_key: user})).distinct()


def scope_tasks_to_user(qs, user):
    """
    Tasks visible when the user can access the parent project.

    Anyone involved in a project (owner / team member / assigned on any
    task or subtask) may READ every task on that project. Write access is
    gated separately via ``user_can_modify_task``.
    """
    if user_has_company_wide_project_access(user):
        return qs
    return qs.filter(project_id__in=accessible_project_ids_for_user(user))


def scope_subtasks_to_user(qs, user):
    """
    Subtasks visible when the user can access the parent project OR is the
    subtask assignee.
    """
    if user_has_company_wide_project_access(user):
        return qs
    return qs.filter(
        Q(task__project_id__in=accessible_project_ids_for_user(user))
        | Q(assignee=user)
    ).distinct()


def _ids_equal(a, b) -> bool:
    if a is None or b is None:
        return False
    return str(a) == str(b)


def user_can_modify_task(user, task) -> bool:
    """
    Write/action access for a task (progress, edit, add subtask).

    True when the user is:
      - company admin (or Django superuser)
      - project owner
      - stage owner of the task's stage
      - primary or secondary assignee
    """
    if not user or not getattr(user, 'is_authenticated', False) or not task:
        return False
    if getattr(user, 'is_superuser', False):
        return True
    from apps.users.models import Role

    if getattr(user, 'role', None) == Role.ADMIN:
        return True

    user_id = getattr(user, 'id', None)
    project = getattr(task, 'project', None)
    if project is not None and _ids_equal(getattr(project, 'owner_id', None), user_id):
        return True

    stage = getattr(task, 'stage_instance', None)
    if stage is not None and _ids_equal(getattr(stage, 'owner_id', None), user_id):
        return True

    if _ids_equal(getattr(task, 'assignee_id', None), user_id):
        return True
    if _ids_equal(getattr(task, 'secondary_assignee_id', None), user_id):
        return True

    # Optional multi-assignee collection if present on the model/instance
    assignees = getattr(task, 'assignees', None)
    if assignees is not None:
        try:
            if hasattr(assignees, 'filter'):
                if assignees.filter(pk=user_id).exists():
                    return True
            elif any(_ids_equal(getattr(a, 'id', a), user_id) for a in assignees):
                return True
        except Exception:
            pass
    return False


def user_can_modify_subtask(user, subtask) -> bool:
    """Write access for a subtask: parent-task modifiers OR subtask assignee."""
    if not user or not getattr(user, 'is_authenticated', False) or not subtask:
        return False
    if _ids_equal(getattr(subtask, 'assignee_id', None), getattr(user, 'id', None)):
        return True
    parent = getattr(subtask, 'task', None)
    return user_can_modify_task(user, parent) if parent is not None else False


def accessible_project_ids_for_user(user):
    """Primary keys of projects the user may access (empty QuerySet of ids for anon)."""
    from apps.projects.models import Project

    if not user or not getattr(user, 'is_authenticated', False):
        return Project.objects.none().values_list('id', flat=True)
    qs = Project.objects.all()
    if getattr(user, 'company_id', None):
        qs = qs.filter(company_id=user.company_id)
    return scope_projects_to_user(qs, user).values_list('id', flat=True)


def scope_reviews_to_user(qs, user):
    """Reviews visible only when their task/subtask project is accessible."""
    if user_has_company_wide_project_access(user):
        return qs
    return qs.filter(
        Q(task__project__owner=user)
        | Q(task__project__team_members=user)
        | Q(subtask__task__project__owner=user)
        | Q(subtask__task__project__team_members=user)
    ).distinct()


def scope_follow_ups_to_user(qs, user):
    """
    Follow-ups linked to an accessible project/task/subtask.
    Unlinked follow-ups (no content_type) are visible only to assignee/creator.
    """
    if user_has_company_wide_project_access(user):
        return qs

    from django.contrib.contenttypes.models import ContentType

    from apps.projects.models import Project
    from apps.tasks.models import Subtask, Task

    project_ids = list(accessible_project_ids_for_user(user))
    project_ct = ContentType.objects.get_for_model(Project)
    task_ct = ContentType.objects.get_for_model(Task)
    subtask_ct = ContentType.objects.get_for_model(Subtask)
    task_ids = Task.objects.filter(project_id__in=project_ids).values_list('id', flat=True)
    subtask_ids = Subtask.objects.filter(task__project_id__in=project_ids).values_list('id', flat=True)

    return qs.filter(
        Q(content_type=project_ct, object_id__in=project_ids)
        | Q(content_type=task_ct, object_id__in=task_ids)
        | Q(content_type=subtask_ct, object_id__in=subtask_ids)
        | (Q(content_type__isnull=True) & (Q(assignee=user) | Q(created_by=user)))
    ).distinct()


def filter_active_projects(qs):
    return qs.filter(status__in=ACTIVE_PROJECT_STATUSES)
