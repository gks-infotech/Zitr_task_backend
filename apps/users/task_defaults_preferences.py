"""
Per-user Task Defaults helpers.

Used by Settings → Task Preferences and Create Task priority pre-fill.
"""
from typing import Any, Dict, Optional, Tuple

DEFAULT_TASK_DEFAULTS = {
    'priority': 'medium',
}

ALLOWED_PRIORITIES = {'low', 'medium', 'high', 'critical'}


def _clean_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def resolve_task_defaults(pref) -> Dict[str, Any]:
    stored = dict(DEFAULT_TASK_DEFAULTS)
    raw = getattr(pref, 'task_defaults', None) if pref else None
    if isinstance(raw, dict):
        stored.update({k: v for k, v in raw.items() if v is not None})

    col_priority = _clean_str(getattr(pref, 'default_task_priority', None) if pref else None)
    if col_priority:
        stored['priority'] = col_priority.lower()
    elif not stored.get('priority'):
        stored['priority'] = DEFAULT_TASK_DEFAULTS['priority']
    else:
        stored['priority'] = str(stored['priority']).lower()

    return stored


def resolve_default_task_priority(pref) -> str:
    defaults = resolve_task_defaults(pref)
    priority = str(defaults.get('priority') or 'medium').lower()
    return priority if priority in ALLOWED_PRIORITIES else 'medium'


def validate_task_defaults_payload(body: dict) -> Tuple[Dict[str, Any], Optional[str]]:
    if not isinstance(body, dict):
        return {}, 'Invalid payload.'

    incoming = body.get('task_defaults') if isinstance(body.get('task_defaults'), dict) else body
    if not isinstance(incoming, dict):
        return {}, 'Invalid task_defaults payload.'

    cleaned: Dict[str, Any] = {}

    if 'priority' in incoming or 'default_task_priority' in incoming:
        raw = incoming.get('priority', incoming.get('default_task_priority'))
        priority = (_clean_str(raw) or '').lower()
        if priority not in ALLOWED_PRIORITIES:
            return {}, f'Unsupported priority: {raw}'
        cleaned['priority'] = priority

    if not cleaned:
        return {}, 'No task default fields provided.'

    return cleaned, None
