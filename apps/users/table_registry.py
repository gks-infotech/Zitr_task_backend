"""
Built-in table modules for Custom Fields / Table View settings.
Company-specific modules & extra fields are stored in CompanyTableModule.
"""

BUILTIN_TABLE_MODULES = [
    {
        'table_key': 'projects',
        'label': 'Projects',
        'description': 'Projects list table columns',
        'columns': [
            {'id': 'code', 'label': 'Project Code', 'visible': True},
            {'id': 'name', 'label': 'Project Name', 'visible': True},
            {'id': 'product_type_name', 'label': 'Product Type', 'visible': True},
            {'id': 'owner_name', 'label': 'Owner', 'visible': True},
            {'id': 'client_name', 'label': 'Client Name', 'visible': True},
            {'id': 'priority', 'label': 'Priority', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'progress', 'label': 'Progress', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'tasks',
        'label': 'Tasks',
        'description': 'Tasks list table columns',
        'columns': [
            {'id': 'task', 'label': 'Task', 'visible': True},
            {'id': 'responsible', 'label': 'Responsible', 'visible': True},
            {'id': 'action', 'label': 'Action', 'visible': True},
            {'id': 'timeline', 'label': 'Timeline', 'visible': True},
            {'id': 'reporting_to', 'label': 'Reporting To', 'visible': True},
            {'id': 'supported_by', 'label': 'Supported By', 'visible': True},
            {'id': 'priority', 'label': 'Priority', 'visible': True},
            {'id': 'progress', 'label': 'Progress', 'visible': True},
        ],
    },
    {
        'table_key': 'subtasks',
        'label': 'Actions',
        'description': 'Actions list table columns',
        'columns': [
            {'id': 'subtask_code', 'label': 'Action Code', 'visible': True},
            {'id': 'title', 'label': 'Action Name', 'visible': True},
            {'id': 'project_name', 'label': 'Project', 'visible': True},
            {'id': 'task_title', 'label': 'Parent Task', 'visible': True},
            {'id': 'assignee_name', 'label': 'Assignee', 'visible': True},
            {'id': 'priority', 'label': 'Priority', 'visible': True},
            {'id': 'due_date', 'label': 'Due Date', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'progress', 'label': 'Progress', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'time_logs',
        'label': 'Time Logs',
        'description': 'Time logs table columns',
        'columns': [
            {'id': 'date', 'label': 'Date', 'visible': True},
            {'id': 'employee', 'label': 'Employee', 'visible': True},
            {'id': 'project', 'label': 'Project', 'visible': True},
            {'id': 'task', 'label': 'Task / Action', 'visible': True},
            {'id': 'task_type', 'label': 'Task Type', 'visible': True},
            {'id': 'hours', 'label': 'Hours Logged', 'visible': True},
            {'id': 'rework_hours', 'label': 'Rework Hours', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'notes', 'label': 'Notes', 'visible': True},
        ],
    },
    {
        'table_key': 'follow_ups',
        'label': 'Follow-ups',
        'description': 'Follow-ups list table columns',
        'columns': [
            {'id': 'follow_up', 'label': 'Follow-up', 'visible': True},
            {'id': 'linked_to', 'label': 'Linked To', 'visible': True},
            {'id': 'follow_up_type', 'label': 'Follow Up Type', 'visible': True},
            {'id': 'priority', 'label': 'Priority', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'due_date', 'label': 'Due Date', 'visible': True},
            {'id': 'assignee', 'label': 'Assignee', 'visible': True},
            {'id': 'last_updated', 'label': 'Last Updated', 'visible': True},
            {'id': 'latest_remarks', 'label': 'Latest Remarks', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'product_types',
        'label': 'Product Types',
        'description': 'Product Types configuration table',
        'columns': [
            {'id': 'name', 'label': 'Name', 'visible': True},
            {'id': 'display_alias', 'label': 'Display Alias', 'visible': True},
            {'id': 'work_model_display', 'label': 'Work Model', 'visible': True},
            {'id': 'workflow', 'label': 'Workflow', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'workflows',
        'label': 'Workflows',
        'description': 'Workflows configuration table',
        'columns': [
            {'id': 'name', 'label': 'Workflow Name', 'visible': True},
            {'id': 'code', 'label': 'Code', 'visible': True},
            {'id': 'stages', 'label': 'Stages', 'visible': True},
            {'id': 'industry_tag', 'label': 'Industry', 'visible': True},
            {'id': 'version', 'label': 'Version', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'stages',
        'label': 'Stages',
        'description': 'Stages configuration table',
        'columns': [
            {'id': 'name', 'label': 'Stage Name', 'visible': True},
            {'id': 'code', 'label': 'Code', 'visible': True},
            {'id': 'order', 'label': 'Order', 'visible': True},
            {'id': 'estimated_duration', 'label': 'Estimated Duration', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'checklists',
        'label': 'Checklists',
        'description': 'Checklists configuration table',
        'columns': [
            {'id': 'name', 'label': 'Checklist Name', 'visible': True},
            {'id': 'category', 'label': 'Category', 'visible': True},
            {'id': 'items', 'label': 'Items', 'visible': True},
            {'id': 'attachment', 'label': 'Attachment', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'last_modified', 'label': 'Last Modified', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'status_reasons',
        'label': 'Status Reasons',
        'description': 'Status reasons configuration table',
        'columns': [
            {'id': 'label', 'label': 'Label', 'visible': True},
            {'id': 'requires_free_text', 'label': 'Requires Free Text', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'reviews',
        'label': 'Reviews',
        'description': 'Reviews list table columns',
        'columns': [
            {'id': 'task_title', 'label': 'Work Item', 'visible': True},
            {'id': 'round_number', 'label': 'Round', 'visible': True},
            {'id': 'task_priority', 'label': 'Priority', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'reviewer_name', 'label': 'Reviewer', 'visible': True},
            {'id': 'task_due_date', 'label': 'Due Date', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'documents',
        'label': 'Documents',
        'description': 'Documents list table columns',
        'columns': [
            {'id': 'name', 'label': 'File Name', 'visible': True},
            {'id': 'project', 'label': 'Project', 'visible': True},
            {'id': 'version', 'label': 'Version', 'visible': True},
            {'id': 'attached_to', 'label': 'Attached To', 'visible': True},
            {'id': 'latest_note', 'label': 'Latest Note', 'visible': True},
            {'id': 'uploaded_by', 'label': 'Uploaded By', 'visible': True},
            {'id': 'created_at', 'label': 'Date', 'visible': True},
            {'id': 'downloads', 'label': 'Downloads', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'users',
        'label': 'Users',
        'description': 'Users list table columns',
        'columns': [
            {'id': 'full_name', 'label': 'User Name', 'visible': True},
            {'id': 'email', 'label': 'Email', 'visible': True},
            {'id': 'role', 'label': 'Role', 'visible': True},
            {'id': 'status', 'label': 'Status', 'visible': True},
            {'id': 'permissions', 'label': 'Permissions', 'visible': True},
        ],
    },
    {
        'table_key': 'activity_log',
        'label': 'Activity Log',
        'description': 'Activity log table columns',
        'columns': [
            {'id': 'created_at', 'label': 'Time', 'visible': True},
            {'id': 'actor', 'label': 'Performed By', 'visible': True},
            {'id': 'action', 'label': 'Action Type', 'visible': True},
            {'id': 'object_type', 'label': 'Object / Entity', 'visible': True},
            {'id': 'field_changed', 'label': 'Field Changed', 'visible': True},
            {'id': 'previous_new', 'label': 'Previous → New', 'visible': True},
            {'id': 'change_reason', 'label': 'Change Reason', 'visible': True},
        ],
    },
    {
        'table_key': 'comments',
        'label': 'Comments',
        'description': 'Comments list / project comment columns',
        'columns': [
            {'id': 'author', 'label': 'Author', 'visible': True},
            {'id': 'content', 'label': 'Comment', 'visible': True},
            {'id': 'comment_type', 'label': 'Type', 'visible': True},
            {'id': 'linked_object', 'label': 'Linked To', 'visible': True},
            {'id': 'project', 'label': 'Project', 'visible': True},
            {'id': 'created_at', 'label': 'When', 'visible': True},
            {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
        ],
    },
    {
        'table_key': 'team_workload',
        'label': 'Team Workload',
        'description': 'Team workload capacity table columns',
        'columns': [
            {'id': 'employee_name', 'label': 'Employee Name', 'visible': True},
            {'id': 'role', 'label': 'Role', 'visible': True},
            {'id': 'tasks', 'label': 'Tasks (Act/Cmp/Ovd)', 'visible': True},
            {'id': 'capacity', 'label': 'Capacity %', 'visible': True},
            {'id': 'hours', 'label': 'Hours', 'visible': True},
            {'id': 'this_week', 'label': 'This Week', 'visible': True},
            {'id': 'this_month', 'label': 'This Month', 'visible': True},
            {'id': 'prev_month', 'label': 'Prev Month', 'visible': True},
            {'id': 'actions', 'label': 'Action', 'visible': True, 'locked': True},
        ],
    },
]


def slugify_table_key(value: str) -> str:
    import re
    key = (value or '').strip().lower().replace(' ', '_').replace('-', '_')
    key = re.sub(r'[^a-z0-9_]', '', key)
    return key[:64]


def normalize_columns(columns):
    cleaned = []
    seen = set()
    for col in columns or []:
        if not isinstance(col, dict) or not col.get('id'):
            continue
        cid = slugify_table_key(str(col['id'])) or str(col['id']).strip()[:64]
        if not cid or cid in seen:
            continue
        seen.add(cid)
        cleaned.append({
            'id': cid,
            'label': str(col.get('label') or cid),
            'visible': bool(col.get('visible', True)),
            'locked': bool(col.get('locked', False)),
        })
    return cleaned
