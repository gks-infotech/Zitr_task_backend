"""
Zitr Task product feature catalog (mirrors user_service PRODUCT_CATALOG for Zitr Task).

Core features are always on for every Zitr Task company.
Optional features are stored on Company.enabled_modules and synced from Platform Admin.
"""

PRODUCT_CODE = 'Zitr Task'

CORE_FEATURES = [
    'zitrflow.core.dashboard',
    'zitrflow.core.projects',
    'zitrflow.core.tasks',
    'zitrflow.core.time_logs',
    'zitrflow.core.product_types',
    'zitrflow.core.comments',
    'zitrflow.core.settings',
    'zitrflow.core.reports',
    'zitrflow.core.activity_log',
]

OPTIONAL_FEATURES = [
    'zitrflow.opt.workflows',
    'zitrflow.opt.stages',
    'zitrflow.opt.followups',
    'zitrflow.opt.reviews',
    'zitrflow.opt.checklists',
    'zitrflow.opt.documents',
]

# Soft dependencies: if parent is enabled, ensure deps are treated as enabled
FEATURE_DEPENDENCIES = {
    'zitrflow.opt.workflows': ['zitrflow.opt.stages'],
}

# Map ERP API erp_resource â†’ feature entitlement
RESOURCE_FEATURE_MAP = {
    'workflows': 'zitrflow.opt.workflows',
    'stages': 'zitrflow.opt.stages',
    'followups': 'zitrflow.opt.followups',
    'reviews': 'zitrflow.opt.reviews',
    'checklists': 'zitrflow.opt.checklists',
    'documents': 'zitrflow.opt.documents',
    # Core resources — no optional gate
    'projects': 'zitrflow.core.projects',
    'tasks': 'zitrflow.core.tasks',
    'subtasks': 'zitrflow.core.tasks',
    'time_logs': 'zitrflow.core.time_logs',
    'product_types': 'zitrflow.core.product_types',
    'status_reasons': 'zitrflow.core.settings',
    'comments': 'zitrflow.core.comments',
    'settings': 'zitrflow.core.settings',
    'reports': 'zitrflow.core.reports',
    'team_workload': 'zitrflow.core.reports',
    'activity_log': 'zitrflow.core.activity_log',
    'org_users': 'zitrflow.core.settings',
}

# Frontend route prefix â†’ feature
ROUTE_FEATURE_MAP = {
    '/configuration/workflows': 'zitrflow.opt.workflows',
    '/configuration/stages': 'zitrflow.opt.stages',
    '/follow-ups': 'zitrflow.opt.followups',
    '/reviews': 'zitrflow.opt.reviews',
    '/approvals': 'zitrflow.opt.reviews',
    '/configuration/checklists': 'zitrflow.opt.checklists',
    '/documents': 'zitrflow.opt.documents',
    '/attachments': 'zitrflow.opt.documents',
}


def all_features() -> list[str]:
    return list(CORE_FEATURES) + list(OPTIONAL_FEATURES)


def normalize_optional(selected: list | None) -> list[str]:
    valid = set(OPTIONAL_FEATURES)
    if selected is None:
        return list(OPTIONAL_FEATURES)
    chosen = {c for c in selected if c in valid}
    # satisfy dependencies
    changed = True
    while changed:
        changed = False
        for code in list(chosen):
            for dep in FEATURE_DEPENDENCIES.get(code, []):
                if dep in valid and dep not in chosen:
                    chosen.add(dep)
                    changed = True
    return [c for c in OPTIONAL_FEATURES if c in chosen]


def effective_modules(optional_selected: list | None) -> list[str]:
    return list(CORE_FEATURES) + normalize_optional(optional_selected)


def company_has_feature(company, feature_code: str) -> bool:
    """
    Return True if the company is entitled to this feature.

    Inactive / unlicensed companies get nothing (including core).
    Core features require an active licensed company.
    Optional features require an explicit code in Company.enabled_modules.
    Empty / missing enabled_modules â†’ core-only for active companies.
    """
    if not feature_code:
        return True
    if company is None:
        return False
    if not getattr(company, 'is_active', True):
        return False
    if feature_code in CORE_FEATURES:
        return True
    enabled = getattr(company, 'enabled_modules', None) or []
    if not enabled:
        return False
    return feature_code in enabled


def resource_allowed(company, resource: str) -> bool:
    feature = RESOURCE_FEATURE_MAP.get(resource)
    if not feature:
        return True
    return company_has_feature(company, feature)


def filter_permission_codes_for_company(company, codes) -> list[str]:
    """Drop zitrflow.{resource}.{action} codes when the company lacks that module."""
    out = []
    for code in codes or []:
        parts = str(code).split('.')
        if (
            len(parts) == 3
            and parts[0] == 'zitrflow'
            and parts[2] in ('view', 'create', 'update', 'delete')
            and not resource_allowed(company, parts[1])
        ):
            continue
        out.append(code)
    return out
