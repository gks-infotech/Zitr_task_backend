"""
Per-user Project Defaults helpers.

Used by Settings → Project Defaults and Create Project priority pre-fill.
"""
from typing import Any, Dict, Optional, Tuple

DEFAULT_PROJECT_DEFAULTS = {
    'status': 'created',
    'priority': 'medium',
    'visibility': 'internal',
    'workflow': '',
    'risk_delay_percentage': 50,
    'risk_overdue_days': 2,
}

ALLOWED_PRIORITIES = {'low', 'medium', 'high', 'critical'}
ALLOWED_STATUSES = {'created', 'in_progress', 'on_hold', 'active', 'draft'}
ALLOWED_VISIBILITY = {'public', 'internal', 'private'}


def _clean_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def resolve_project_defaults(pref) -> Dict[str, Any]:
    stored = dict(DEFAULT_PROJECT_DEFAULTS)
    raw = getattr(pref, 'project_defaults', None) if pref else None
    if isinstance(raw, dict):
        stored.update({k: v for k, v in raw.items() if v is not None})

    # Prefer dedicated column when set
    col_priority = _clean_str(getattr(pref, 'default_project_priority', None) if pref else None)
    if col_priority:
        stored['priority'] = col_priority.lower()
    elif not stored.get('priority'):
        stored['priority'] = DEFAULT_PROJECT_DEFAULTS['priority']
    else:
        stored['priority'] = str(stored['priority']).lower()

    return stored


def resolve_default_project_priority(pref) -> str:
    defaults = resolve_project_defaults(pref)
    priority = str(defaults.get('priority') or 'medium').lower()
    return priority if priority in ALLOWED_PRIORITIES else 'medium'


def validate_project_defaults_payload(body: dict) -> Tuple[Dict[str, Any], Optional[str]]:
    if not isinstance(body, dict):
        return {}, 'Invalid payload.'

    incoming = body.get('project_defaults') if isinstance(body.get('project_defaults'), dict) else body
    if not isinstance(incoming, dict):
        return {}, 'Invalid project_defaults payload.'

    cleaned: Dict[str, Any] = {}

    if 'priority' in incoming or 'default_project_priority' in incoming:
        raw = incoming.get('priority', incoming.get('default_project_priority'))
        priority = (_clean_str(raw) or '').lower()
        if priority not in ALLOWED_PRIORITIES:
            return {}, f'Unsupported priority: {raw}'
        cleaned['priority'] = priority

    if 'status' in incoming:
        status = (_clean_str(incoming.get('status')) or '').lower()
        if status and status not in ALLOWED_STATUSES:
            return {}, f'Unsupported status: {incoming.get("status")}'
        cleaned['status'] = status or DEFAULT_PROJECT_DEFAULTS['status']

    if 'visibility' in incoming:
        visibility = (_clean_str(incoming.get('visibility')) or '').lower()
        if visibility and visibility not in ALLOWED_VISIBILITY:
            return {}, f'Unsupported visibility: {incoming.get("visibility")}'
        cleaned['visibility'] = visibility or DEFAULT_PROJECT_DEFAULTS['visibility']

    if 'workflow' in incoming:
        cleaned['workflow'] = _clean_str(incoming.get('workflow')) or ''

    if 'risk_delay_percentage' in incoming:
        try:
            pct = int(incoming.get('risk_delay_percentage'))
        except (TypeError, ValueError):
            return {}, 'risk_delay_percentage must be an integer.'
        cleaned['risk_delay_percentage'] = max(0, min(100, pct))

    if 'risk_overdue_days' in incoming:
        try:
            days = int(incoming.get('risk_overdue_days'))
        except (TypeError, ValueError):
            return {}, 'risk_overdue_days must be an integer.'
        cleaned['risk_overdue_days'] = max(0, days)

    if not cleaned:
        return {}, 'No project default fields provided.'

    return cleaned, None
