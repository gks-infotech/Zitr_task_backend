"""
Predefined Zitrflow permission catalog.
Codes follow: zitrflow.{resource}.{action}
"""

RESOURCES = [
    ('projects', 'Projects'),
    ('tasks', 'Tasks'),
    ('subtasks', 'Subtasks'),
    ('product_types', 'Product Types'),
    ('status_reasons', 'Status Reasons'),
    ('workflows', 'Workflows'),
    ('stages', 'Stages'),
    ('settings', 'Settings'),
    ('checklists', 'Checklists'),
    ('followups', 'Follow-ups'),
    ('reviews', 'Reviews'),
    ('documents', 'Documents'),
    ('comments', 'Comments'),
    ('time_logs', 'Time Logs'),
    ('reports', 'Reports'),
    ('team_workload', 'Team Workload'),
    ('activity_log', 'Activity Log'),
    ('org_users', 'Organization Users'),
    ('user_permissions', 'User Permissions'),
]

ACTIONS = [
    ('view', 'View'),
    ('create', 'Create'),
    ('update', 'Update'),
    ('delete', 'Delete'),
]

# Aggregate / bootstrap codes (not resource.action quadruplets)
EXTRA_PERMISSIONS = [
    ('zitrflow.config', 'config', 'all', 'Full module configuration', 'Grants broad Zitr Task configuration access'),
    ('zitrflow.manage', 'manage', 'all', 'Module manage', 'Grants manager-level Zitr Task access'),
    ('zitrflow.view', 'view_all', 'all', 'Module view', 'Grants read-only module access'),
]


def iter_catalog():
    for resource, resource_label in RESOURCES:
        for action, action_label in ACTIONS:
            code = f'zitrflow.{resource}.{action}'
            yield {
                'code': code,
                'resource': resource,
                'action': action,
                'label': f'{resource_label} — {action_label}',
                'description': f'{action_label} access for {resource_label.lower()}.',
            }
    for code, resource, action, label, description in EXTRA_PERMISSIONS:
        yield {
            'code': code,
            'resource': resource,
            'action': action,
            'label': label,
            'description': description,
        }
