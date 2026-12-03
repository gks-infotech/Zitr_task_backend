"""
Branch / org-unit scoping for multi-branch tenants.

JWT claims (User service): branch_ids, default_branch_id, access_scope.
Header: X-Branch-Id = active mirror Branch.id (Zitr Task UUID).

Compatibility: when access_scope=all, no branch_ids, or filtering disabled →
company-wide behaviour (no branch filter).
"""
from __future__ import annotations

import logging
import uuid
from typing import Iterable, List, Optional, Set

from django.db.models import Q
from rest_framework.exceptions import PermissionDenied

from .models import Branch

logger = logging.getLogger(__name__)

BRANCH_HEADER = 'HTTP_X_BRANCH_ID'
EXPANDING_UNIT_TYPES = frozenset({
    Branch.UnitType.HEAD_OFFICE,
    Branch.UnitType.ZONAL_OFFICE,
})


def _token_claim(request, *keys):
    token = getattr(request, 'auth', None)
    if token is None:
        return None
    for key in keys:
        if hasattr(token, 'get'):
            val = token.get(key)
        elif isinstance(token, dict):
            val = token.get(key)
        else:
            val = None
        if val not in (None, ''):
            return val
    return None


def parse_uuid(value) -> Optional[uuid.UUID]:
    if value in (None, ''):
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def jwt_branch_claims(request) -> tuple[List[uuid.UUID], Optional[uuid.UUID], str]:
    """Return (branch_external_ids, default_external_id, access_scope)."""
    raw_ids = _token_claim(request, 'branch_ids') or []
    if not isinstance(raw_ids, (list, tuple)):
        raw_ids = []
    branch_ids = []
    for raw in raw_ids:
        uid = parse_uuid(raw)
        if uid:
            branch_ids.append(uid)
    default_id = parse_uuid(_token_claim(request, 'default_branch_id'))
    access_scope = (str(_token_claim(request, 'access_scope') or '')).strip().lower()
    return branch_ids, default_id, access_scope


def ensure_branch_mirrors(
    company,
    external_ids: Iterable[uuid.UUID],
    names: Optional[dict] = None,
    meta: Optional[dict] = None,
) -> List[Branch]:
    """
    Upsert Branch rows keyed by external_id for the company.
    names: optional {external_id_str: name}
    meta: optional {external_id_str: {code, unit_type, parent_external_id}}
    """
    if not company:
        return []
    names = names or {}
    meta = meta or {}
    mirrors = []
    # First pass: create/update without parent links
    for ext_id in external_ids:
        key = str(ext_id)
        info = meta.get(key) or {}
        defaults = {
            'name': names.get(key) or info.get('name') or f'Branch {key[:8]}',
            'code': info.get('code') or '',
            'unit_type': info.get('unit_type') or Branch.UnitType.BRANCH,
            'is_active': True,
        }
        branch, created = Branch.objects.get_or_create(
            company=company,
            external_id=ext_id,
            defaults=defaults,
        )
        update_fields = []
        if info.get('code') and branch.code != info['code']:
            branch.code = info['code']
            update_fields.append('code')
        if info.get('unit_type') and branch.unit_type != info['unit_type']:
            branch.unit_type = info['unit_type']
            update_fields.append('unit_type')
        if names.get(key) and branch.name != names[key]:
            branch.name = names[key]
            update_fields.append('name')
        elif info.get('name') and branch.name != info['name']:
            branch.name = info['name']
            update_fields.append('name')
        if update_fields:
            update_fields.append('updated_at')
            branch.save(update_fields=update_fields)
        mirrors.append(branch)

    # Second pass: wire parent links from parent_external_id
    by_ext = {str(b.external_id): b for b in mirrors if b.external_id}
    # Also load any existing parents not in this batch
    parent_exts = []
    for ext_id in external_ids:
        info = meta.get(str(ext_id)) or {}
        pe = info.get('parent_external_id')
        if pe:
            parent_exts.append(parse_uuid(pe))
    parent_exts = [p for p in parent_exts if p]
    if parent_exts:
        for p in Branch.objects.filter(company=company, external_id__in=parent_exts):
            by_ext[str(p.external_id)] = p

    for ext_id in external_ids:
        info = meta.get(str(ext_id)) or {}
        pe = info.get('parent_external_id')
        if not pe:
            continue
        child = by_ext.get(str(ext_id))
        parent = by_ext.get(str(pe))
        if child and parent and child.parent_id != parent.id:
            child.parent = parent
            child.save(update_fields=['parent', 'updated_at'])
    return mirrors


def map_unit_type_from_central(branch_type: str = '', level_name: str = '') -> str:
    """Map User-service branch_type / hierarchy level name → Zitr Task unit_type."""
    bt = (branch_type or '').strip().lower()
    ln = (level_name or '').strip().lower()
    if bt == 'head_office' or 'head office' in ln:
        return Branch.UnitType.HEAD_OFFICE
    if 'zonal' in ln or bt in ('regional_office', 'zonal_office'):
        return Branch.UnitType.ZONAL_OFFICE
    if bt or ln:
        return Branch.UnitType.BRANCH
    return Branch.UnitType.BRANCH


def expand_branch_ids(branch: Branch) -> List[uuid.UUID]:
    """
    Head Office / Zonal Office → self + all descendants.
    Leaf branch → [self].
    """
    if branch.unit_type in EXPANDING_UNIT_TYPES:
        return list(branch.descendant_ids(include_self=True))
    return [branch.id]


def _multiple_branches_enabled_for_company(company) -> bool:
    if not company:
        return False
    prefs = company.preferences or {}
    return bool(prefs.get('multiple_branches_enabled'))


def resolve_authorised_mirror_branches(request) -> List[Branch]:
    """
    Org units the user may switch to (exact units only — no descendant expansion).
    """
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False) or not user.company_id:
        return []

    external_ids, _, access_scope = jwt_branch_claims(request)
    all_mirrors = list(
        Branch.objects.filter(company_id=user.company_id, is_active=True).order_by('name')
    )
    if access_scope == 'all':
        return all_mirrors
    if not external_ids:
        return []

    ensure_branch_mirrors(user.company, external_ids)
    ext_set = {str(x) for x in external_ids}
    return [b for b in all_mirrors if b.external_id and str(b.external_id) in ext_set]


def resolve_authorised_branch_ids(request) -> Set[uuid.UUID]:
    """Zitr Task Branch PKs the user may select in the hierarchy switcher."""
    return {b.id for b in resolve_authorised_mirror_branches(request)}


def _company_branch_count(company_id) -> int:
    if not company_id:
        return 0
    return Branch.objects.filter(company_id=company_id, is_active=True).count()


def branch_filtering_enabled(request) -> bool:
    """
    Turn on hierarchy isolation when multiple branches is active and the tenant
    has mirrored org units. JWT claim takes precedence over stale company prefs.
    """
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False) or not user.company_id:
        return False

    external_ids, _, access_scope = jwt_branch_claims(request)
    multi_claim = _token_claim(request, 'multiple_branches_enabled')
    multi_from_jwt = None
    if multi_claim is not None:
        multi_from_jwt = bool(multi_claim) and str(multi_claim).lower() not in ('0', 'false', 'none')

    # Refresh preference from JWT when central says multi-branch is on
    if multi_from_jwt and not _multiple_branches_enabled_for_company(user.company):
        prefs = dict(user.company.preferences or {})
        prefs['multiple_branches_enabled'] = True
        user.company.preferences = prefs
        user.company.save(update_fields=['preferences', 'updated_at'])

    multi_from_company = _multiple_branches_enabled_for_company(user.company)
    multi = multi_from_jwt if multi_from_jwt is not None else multi_from_company

    branch_count = _company_branch_count(user.company_id)
    if not multi and branch_count > 1:
        # Mirrors exist but preference never synced — still isolate
        multi = True

    if not multi:
        return False

    if access_scope == 'branch' and external_ids:
        return True

    if access_scope == 'all':
        return branch_count > 0

    return bool(external_ids)


def active_scope_branch_ids(request) -> Optional[Set[uuid.UUID]]:
    """
    Exact active org unit only — no parent/child expansion.
    Returns empty set when filtering is on but no active unit (blocks data leak).
    """
    if not getattr(request, 'branch_filtering_enabled', False):
        return None
    active_id = getattr(request, 'active_branch_id', None)
    if not active_id:
        return set()
    return {active_id}


def apply_branch_scope(qs, request, field='branch_id', strict=True):
    """
    Restrict queryset to active branch scope.
    strict=False: include null branch rows (legacy transactional data).
    strict=True: only rows tagged to the active scope (config / hierarchy-isolated data).
    No-op when branch filtering is disabled.
    """
    ensure = getattr(request, 'ensure_branch_context', None)
    if callable(ensure):
        ensure()
    scope = active_scope_branch_ids(request)
    if scope is None:
        return qs
    if not scope:
        return qs.none()
    if strict:
        return qs.filter(**{f'{field}__in': list(scope)})
    return qs.filter(Q(**{f'{field}__in': list(scope)}) | Q(**{f'{field}__isnull': True}))


def _object_branch_id(obj, field='branch_id'):
    """Resolve branch id from object, supporting ORM lookup paths like stage__branch_id."""
    if '__' in field:
        parts = field.split('__')
        if parts[-1] == 'branch_id' and len(parts) > 1:
            parent = obj
            for part in parts[:-1]:
                parent = getattr(parent, part, None)
                if parent is None:
                    return None
            return getattr(parent, 'branch_id', None)
    return getattr(obj, field, None)


def assert_object_branch_allowed(obj, request, field='branch_id', strict=False):
    """Raise PermissionDenied if object's branch is outside active scope."""
    ensure = getattr(request, 'ensure_branch_context', None)
    if callable(ensure):
        ensure()
    scope = active_scope_branch_ids(request)
    if scope is None:
        return
    branch_id = _object_branch_id(obj, field)
    if branch_id is None:
        if strict:
            raise PermissionDenied('You do not have access to this branch\'s data.')
        return  # legacy / company-wide
    if branch_id not in scope:
        raise PermissionDenied('You do not have access to this branch\'s data.')


def resolve_active_branch_id(request, authorised: List[Branch]) -> Optional[uuid.UUID]:
    """
    Pick active Branch.id from X-Branch-Id header, default claim, or sole authorised branch.

    Stale X-Branch-Id values (common after tenant switch / local→server) are
    ignored and we fall back to the default unit — raising 403 here turned
    empty live lists into "Could not load tasks" instead of an empty state.
    """
    if not authorised:
        return None

    allowed = {b.id for b in authorised}

    header_raw = request.META.get(BRANCH_HEADER)
    if not header_raw:
        try:
            header_raw = request.headers.get('X-Branch-Id')
        except Exception:
            header_raw = None
    header_id = parse_uuid(header_raw)
    if header_id:
        if header_id in allowed:
            return header_id
        logger.warning(
            'Ignoring unauthorised X-Branch-Id %s; falling back to default unit',
            header_id,
        )

    _, default_ext, _ = jwt_branch_claims(request)
    if default_ext:
        for b in authorised:
            if b.external_id == default_ext:
                return b.id

    if len(authorised) == 1:
        return authorised[0].id

    return authorised[0].id if authorised else None


def default_branch_for_create(request) -> Optional[Branch]:
    """Branch to stamp on new transactional records when filtering is on."""
    ensure = getattr(request, 'ensure_branch_context', None)
    if callable(ensure):
        ensure()
    if not getattr(request, 'branch_filtering_enabled', False):
        return None
    active_id = getattr(request, 'active_branch_id', None)
    if not active_id:
        return None
    return Branch.objects.filter(id=active_id).first()


def require_branch_for_create(request) -> Optional[Branch]:
    """
    Like default_branch_for_create, but when multi-branch filtering is on,
    refuse creates without an active unit so records are never invisible
    under strict apply_branch_scope (list-after-create parity).
    """
    branch = default_branch_for_create(request)
    if getattr(request, 'branch_filtering_enabled', False) and branch is None:
        raise PermissionDenied(
            'Select an organisation unit before creating records.'
        )
    return branch


def branches_payload(request) -> dict:
    """Payload fragment for /auth/me/."""
    ensure = getattr(request, 'ensure_branch_context', None)
    if callable(ensure):
        ensure()
    filtering = getattr(request, 'branch_filtering_enabled', False)
    _, _, access_scope = jwt_branch_claims(request)
    if not filtering:
        return {
            'branches': [],
            'active_branch_id': None,
            'branch_filtering_enabled': False,
            'access_scope': access_scope or 'all',
        }

    authorised = getattr(request, 'authorised_branches', None) or resolve_authorised_mirror_branches(request)
    # Switcher shows assigned roots (JWT branches), not every expanded child.
    # access_scope=all → all company branches are switchable.
    external_ids, default_ext, access_scope = jwt_branch_claims(request)
    if access_scope == 'all':
        switcher = authorised
    else:
        switcher = [b for b in authorised if b.external_id in external_ids] or authorised
    active_id = getattr(request, 'active_branch_id', None)

    return {
        'branches': [
            {
                'id': str(b.id),
                'external_id': str(b.external_id) if b.external_id else None,
                'name': b.name,
                'code': b.code or '',
                'unit_type': b.unit_type,
                'parent_id': str(b.parent_id) if b.parent_id else None,
                'is_default': bool(default_ext and b.external_id == default_ext),
            }
            for b in switcher
        ],
        'active_branch_id': str(active_id) if active_id else None,
        'branch_filtering_enabled': True,
        'access_scope': access_scope or 'branch',
    }


def attach_branch_context(request):
    """Populate request.* branch attributes used by views/filters."""
    request.branch_filtering_enabled = False
    request.authorised_branch_ids = set()
    request.active_branch_id = None
    request.authorised_branches = []

    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False):
        return

    from apps.tenancy.branch_sync import sync_branches_from_jwt, refresh_company_branches_from_central
    if user.company_id:
        sync_branches_from_jwt(request, user.company)
        multi_claim = _token_claim(request, 'multiple_branches_enabled')
        needs_force = (
            multi_claim is not None
            and bool(multi_claim)
            and not _multiple_branches_enabled_for_company(user.company)
        )
        try:
            refresh_company_branches_from_central(user.company, force=needs_force)
        except Exception:
            logger.exception('HTTP org sync failed for company %s', user.company_id)
        user.company.refresh_from_db()
        try:
            from apps.users.user_access_sync import refresh_company_user_access_from_central
            refresh_company_user_access_from_central(user.company, force=needs_force)
        except Exception:
            logger.exception('HTTP user-access sync failed for company %s', user.company_id)

    if not branch_filtering_enabled(request):
        return

    authorised = resolve_authorised_mirror_branches(request)
    request.authorised_branches = authorised
    request.authorised_branch_ids = resolve_authorised_branch_ids(request)
    request.branch_filtering_enabled = bool(authorised)
    if not authorised:
        request.branch_filtering_enabled = False
        return

    request.active_branch_id = resolve_active_branch_id(request, authorised)
