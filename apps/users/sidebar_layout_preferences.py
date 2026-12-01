"""
Per-user sidebar layout helpers (section order + item visibility).
"""
from typing import Any, Dict, List, Optional, Tuple

# Stable catalog — keep ids in sync with frontend `sidebarNavCatalog.ts`
DEFAULT_SIDEBAR_SECTIONS: List[Dict[str, Any]] = [
    {
        'id': 'overview',
        'items': [
            {'id': 'dashboard', 'required': True},
            {'id': 'my-tasks', 'required': False},
        ],
    },
    {
        'id': 'execution',
        'items': [
            {'id': 'projects', 'required': False},
            {'id': 'tasks', 'required': False},
            {'id': 'subtasks', 'required': False},
            {'id': 'time-logs', 'required': False},
            {'id': 'documents', 'required': False},
        ],
    },
    {
        'id': 'collaboration',
        'items': [
            {'id': 'followups', 'required': False},
            {'id': 'reviews', 'required': False},
            {'id': 'comments', 'required': False},
        ],
    },
    {
        'id': 'intelligence',
        'items': [
            {'id': 'reports', 'required': False},
            {'id': 'team-workload', 'required': False},
            {'id': 'audit-log', 'required': False},
        ],
    },
    {
        'id': 'configuration',
        'items': [
            {'id': 'product-types', 'required': False},
            {'id': 'workflows', 'required': False},
            {'id': 'stages', 'required': False},
            {'id': 'checklists', 'required': False},
            {'id': 'status-reasons', 'required': False},
            {'id': 'users', 'required': False},
            {'id': 'settings', 'required': True},
        ],
    },
]

KNOWN_ITEM_IDS = {
    item['id']
    for section in DEFAULT_SIDEBAR_SECTIONS
    for item in section['items']
}
REQUIRED_ITEM_IDS = {
    item['id']
    for section in DEFAULT_SIDEBAR_SECTIONS
    for item in section['items']
    if item.get('required')
}
SECTION_ORDER = [section['id'] for section in DEFAULT_SIDEBAR_SECTIONS]
DEFAULT_ITEMS_BY_SECTION = {
    section['id']: [item['id'] for item in section['items']]
    for section in DEFAULT_SIDEBAR_SECTIONS
}


def _default_layout() -> Dict[str, Any]:
    return {
        'sections': [
            {
                'id': section['id'],
                'items': [
                    {
                        'id': item['id'],
                        'visible': True,
                        'required': bool(item.get('required')),
                    }
                    for item in section['items']
                ],
            }
            for section in DEFAULT_SIDEBAR_SECTIONS
        ]
    }


def resolve_sidebar_layout(pref) -> Dict[str, Any]:
    """Merge stored prefs onto catalog defaults (never drop required items)."""
    stored = getattr(pref, 'sidebar_layout', None) if pref else None
    if not isinstance(stored, dict):
        return _default_layout()

    stored_sections = stored.get('sections')
    if not isinstance(stored_sections, list):
        return _default_layout()

    by_section: Dict[str, List[Dict[str, Any]]] = {}
    for raw_section in stored_sections:
        if not isinstance(raw_section, dict):
            continue
        section_id = str(raw_section.get('id') or '').strip()
        if section_id not in DEFAULT_ITEMS_BY_SECTION:
            continue
        raw_items = raw_section.get('items')
        if not isinstance(raw_items, list):
            continue
        cleaned_items: List[Dict[str, Any]] = []
        seen = set()
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                continue
            item_id = str(raw_item.get('id') or '').strip()
            if item_id not in KNOWN_ITEM_IDS or item_id in seen:
                continue
            if item_id not in DEFAULT_ITEMS_BY_SECTION[section_id]:
                continue
            seen.add(item_id)
            required = item_id in REQUIRED_ITEM_IDS
            visible = True if required else bool(raw_item.get('visible', True))
            cleaned_items.append({
                'id': item_id,
                'visible': visible,
                'required': required,
            })
        # Append any catalog items missing from stored order
        for item_id in DEFAULT_ITEMS_BY_SECTION[section_id]:
            if item_id in seen:
                continue
            cleaned_items.append({
                'id': item_id,
                'visible': True,
                'required': item_id in REQUIRED_ITEM_IDS,
            })
        by_section[section_id] = cleaned_items

    sections: List[Dict[str, Any]] = []
    for section_id in SECTION_ORDER:
        items = by_section.get(section_id)
        if not items:
            items = [
                {
                    'id': item_id,
                    'visible': True,
                    'required': item_id in REQUIRED_ITEM_IDS,
                }
                for item_id in DEFAULT_ITEMS_BY_SECTION[section_id]
            ]
        sections.append({'id': section_id, 'items': items})

    return {'sections': sections}


def validate_sidebar_layout_payload(body: dict) -> Tuple[Dict[str, Any], Optional[str]]:
    if not isinstance(body, dict):
        return {}, 'Invalid payload.'

    incoming = body.get('sidebar_layout') if isinstance(body.get('sidebar_layout'), dict) else body
    if not isinstance(incoming, dict):
        return {}, 'Invalid sidebar_layout payload.'

    raw_sections = incoming.get('sections')
    if not isinstance(raw_sections, list):
        return {}, 'sidebar_layout.sections must be a list.'

    # Reuse resolver against a stub so required/visibility rules stay consistent
    class _Stub:
        sidebar_layout = {'sections': raw_sections}

    return resolve_sidebar_layout(_Stub()), None
