"""
Per-user UI terminology defaults + merge/validate helpers.
Display labels only — never used as API entity keys.
"""
from copy import deepcopy

TERMINOLOGY_KEYS = (
    'dashboard',
    'personal_task',
    'projects',
    'tasks',
    'subtask',
    'time_log',
    'documents',
    'follow_up',
    'reviews',
    'comments',
    'report',
    'team_workload',
    'activity_log',
    'product_type',
    'workflow',
    'stage',
    'checklist',
    'status_reasons',
    'users',
    'settings',
)

DEFAULT_TERMINOLOGY = {
    'dashboard': 'Dashboard',
    'personal_task': 'Personal Task',
    'projects': 'Projects',
    'tasks': 'Tasks',
    'subtask': 'Sub Task',
    'time_log': 'Time Log',
    'documents': 'Documents',
    'follow_up': 'Follow up',
    'reviews': 'Reviews',
    'comments': 'Comments',
    'report': 'Report',
    'team_workload': 'Team Workload',
    'activity_log': 'Activity Log',
    'product_type': 'Product Type',
    'workflow': 'Workflow',
    'stage': 'Stage',
    'checklist': 'Checklist',
    'status_reasons': 'Status Reasons',
    'users': 'Users',
    'settings': 'Settings',
}

MAX_LABEL_LEN = 50


def _coerce_label(value, fallback: str) -> str:
    if isinstance(value, dict):
        # Legacy singular/plural objects → prefer plural then singular
        raw = value.get('plural') or value.get('singular') or ''
    else:
        raw = value if isinstance(value, str) else ''
    text = (raw or '').strip()
    if not text:
        return fallback
    return text[:MAX_LABEL_LEN]


def merge_terminology(stored) -> dict:
    """Return full 20-key map: defaults overlaid with user overrides."""
    result = deepcopy(DEFAULT_TERMINOLOGY)
    if not isinstance(stored, dict):
        return result
    for key in TERMINOLOGY_KEYS:
        if key in stored:
            result[key] = _coerce_label(stored.get(key), DEFAULT_TERMINOLOGY[key])
    return result


def validate_and_normalize_terminology(payload):
    """
    Validate PUT body fragment.
    Returns (normalized_partial_or_full, error_message).
    Unknown keys → error. Empty values fall back to default.
    """
    if payload is None:
        return {}, None
    if not isinstance(payload, dict):
        return None, 'terminology must be an object.'

    unknown = [k for k in payload.keys() if k not in TERMINOLOGY_KEYS]
    if unknown:
        return None, f'Unknown terminology keys: {", ".join(sorted(unknown))}.'

    cleaned = {}
    for key in TERMINOLOGY_KEYS:
        if key not in payload:
            continue
        cleaned[key] = _coerce_label(payload.get(key), DEFAULT_TERMINOLOGY[key])
    return cleaned, None
