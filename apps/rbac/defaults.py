"""
Default role_slug → permission code templates (seeded into RolePermissionDefault).
Mirrors the historic frontend ROLE_PERMISSIONS / backend Role helpers.
"""


def _codes(resource, *actions):
    return [f'zitrflow.{resource}.{a}' for a in actions]


def _all_for(*resources):
    codes = []
    for r in resources:
        codes.extend(_codes(r, 'view', 'create', 'update', 'delete'))
    return codes


def _view_create_update(*resources):
    codes = []
    for r in resources:
        codes.extend(_codes(r, 'view', 'create', 'update'))
    return codes


def _view_only(*resources):
    codes = []
    for r in resources:
        codes.extend(_codes(r, 'view'))
    return codes


_ALL_RESOURCES = [
    'projects', 'tasks', 'subtasks', 'product_types', 'status_reasons', 'workflows', 'stages',
    'settings', 'checklists', 'followups', 'reviews', 'documents', 'comments',
    'time_logs', 'reports', 'team_workload', 'activity_log', 'org_users', 'user_permissions',
]

DEFAULT_ROLE_PERMISSIONS = {
    'admin': (
        _all_for(*_ALL_RESOURCES)
        + ['zitrflow.config', 'zitrflow.manage', 'zitrflow.view']
    ),
    # CEO: executive company-wide visibility — same module matrix as Admin
    # (map a User-service "CEO" role onto this template in Settings).
    'ceo': (
        _all_for(*_ALL_RESOURCES)
        + ['zitrflow.config', 'zitrflow.manage', 'zitrflow.view']
    ),
    'manager': (
        _all_for(
            'projects', 'tasks', 'subtasks', 'product_types', 'status_reasons', 'workflows', 'stages',
            'checklists', 'followups', 'reviews', 'documents', 'comments', 'time_logs',
            'reports', 'team_workload', 'activity_log',
        )
        + _view_only('org_users')
        + _codes('settings', 'view', 'update')
        + ['zitrflow.manage', 'zitrflow.view']
    ),
    'coordinator': (
        _view_create_update(
            'projects', 'tasks', 'subtasks', 'stages', 'followups', 'reviews',
            'documents', 'comments', 'time_logs',
        )
        + _view_only(
            'product_types', 'status_reasons', 'workflows', 'checklists',
            'reports', 'team_workload', 'settings',
        )
        + ['zitrflow.view']
    ),
    'employee': (
        _view_only(
            'projects', 'product_types', 'status_reasons', 'workflows', 'stages', 'checklists',
            'documents', 'reports',
        )
        + _view_create_update('tasks', 'subtasks', 'followups', 'reviews', 'comments', 'time_logs')
        + ['zitrflow.view']
    ),
    'reviewer': (
        _view_only(
            'projects', 'tasks', 'subtasks', 'product_types', 'status_reasons', 'workflows',
            'stages', 'followups', 'documents',
        )
        + _view_create_update('reviews')
        + _codes('comments', 'view', 'create')
        + ['zitrflow.view']
    ),
}


def normalized_defaults():
    """Return role_slug → sorted unique codes."""
    return {slug: sorted(set(codes)) for slug, codes in DEFAULT_ROLE_PERMISSIONS.items()}
