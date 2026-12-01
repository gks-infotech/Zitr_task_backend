"""
RBAC resolution, seeding, cache invalidation, and central roles client.
"""
from __future__ import annotations

import logging
import uuid
from typing import Iterable, Optional, Set

from urllib.error import URLError, HTTPError
from urllib.request import Request, urlopen
import json

from django.conf import settings
from django.core.cache import cache
from django.db import transaction

from apps.users.models import Role

from .catalog import iter_catalog
from .defaults import normalized_defaults
from .models import (
    Permission,
    RolePermission,
    RolePermissionAudit,
    RolePermissionDefault,
    CentralRoleMapping,
    UserPermissionOverride,
    UserPermissionAudit,
    HARDCODED_ROLE_CHOICES,
    synthetic_role_id,
)

logger = logging.getLogger(__name__)

CACHE_PREFIX = 'zitr_rbac_perms'

# Central User-service slugs → Zitrflow default template slugs
ROLE_SLUG_ALIASES = {
    'staff': 'employee',
    'tenant_admin': 'admin',
}


def normalize_role_slug(slug: str) -> str:
    slug = (slug or '').strip().lower().replace('-', '_')
    return ROLE_SLUG_ALIASES.get(slug, slug)


def cache_ttl() -> int:
    return int(getattr(settings, 'ROLE_PERMISSION_CACHE_TTL', 60))


def perms_cache_key(company_id, role_key: str) -> str:
    ver = cache.get(f'{CACHE_PREFIX}:ver:{company_id}') or 0
    return f'{CACHE_PREFIX}:{company_id}:v{ver}:{role_key}'


def invalidate_role_permission_cache(company_id, central_role_id=None, role_slug: str = ''):
    keys = []
    if central_role_id:
        keys.append(perms_cache_key(company_id, str(central_role_id)))
    if role_slug:
        keys.append(perms_cache_key(company_id, role_slug))
    if keys:
        cache.delete_many(keys)
    # Bump version so per-user effective permission caches invalidate
    ver_key = f'{CACHE_PREFIX}:ver:{company_id}'
    cache.set(ver_key, (cache.get(ver_key) or 0) + 1, timeout=None)


def invalidate_user_permission_cache(company_id, user_id):
    """Invalidate cached effective permissions for a specific user."""
    invalidate_role_permission_cache(company_id)
    cache.delete(f'{CACHE_PREFIX}:user:{company_id}:{user_id}')


@transaction.atomic
def seed_permission_catalog() -> int:
    """Upsert the predefined permission catalog. Returns count of codes."""
    count = 0
    for item in iter_catalog():
        Permission.objects.update_or_create(
            code=item['code'],
            defaults={
                'resource': item['resource'],
                'action': item['action'],
                'label': item['label'],
                'description': item['description'],
                'is_active': True,
            },
        )
        count += 1
    return count


@transaction.atomic
def seed_role_permission_defaults() -> int:
    """Upsert RolePermissionDefault from DEFAULT_ROLE_PERMISSIONS."""
    seed_permission_catalog()
    code_map = {p.code: p for p in Permission.objects.all()}
    created = 0
    for slug, codes in normalized_defaults().items():
        for code in codes:
            perm = code_map.get(code)
            if not perm:
                continue
            _, was_created = RolePermissionDefault.objects.get_or_create(
                role_slug=slug,
                permission=perm,
            )
            if was_created:
                created += 1
    return created


@transaction.atomic
def seed_company_rbac(company, roles: Optional[Iterable[dict]] = None) -> int:
    """
    Copy RolePermissionDefault into RolePermission for a company.
    `roles` optional list of {id, slug, name} from central; otherwise seeds
    built-in Role slugs with synthetic role ids.
    Skips roles that already have any RolePermission rows.
    Returns number of rows created.
    """
    seed_role_permission_defaults()
    defaults_by_slug = {}
    for row in RolePermissionDefault.objects.select_related('permission'):
        defaults_by_slug.setdefault(row.role_slug, []).append(row.permission)

    if roles is None:
        roles = [
            {
                'id': synthetic_role_id(company.id, slug),
                'slug': slug,
                'name': label,
            }
            for slug, label in Role.choices
        ]

    created = 0
    for role in roles:
        role_id = uuid.UUID(str(role['id']))
        slug = (role.get('slug') or '').strip().lower()
        name = role.get('name') or slug
        if RolePermission.objects.filter(company=company, central_role_id=role_id).exists():
            continue
        # Role was customized then cleared (empty save deletes all rows). Do not
        # silently restore template defaults when Roles settings page reloads.
        if RolePermissionAudit.objects.filter(
            company=company, central_role_id=role_id
        ).exists():
            continue
        perms = defaults_by_slug.get(slug, [])
        if not perms and slug == 'admin':
            perms = list(Permission.objects.filter(is_active=True))
        for perm in perms:
            RolePermission.objects.create(
                company=company,
                central_role_id=role_id,
                role_slug=slug,
                role_name=name,
                permission=perm,
            )
            created += 1
    # New catalog resources (e.g. documents) for roles that already have a matrix
    created += fill_missing_resource_defaults(company, roles=roles)
    return created


@transaction.atomic
def fill_missing_resource_defaults(company, roles: Optional[Iterable[dict]] = None) -> int:
    """
    Add template defaults only for resources a role has never been granted.
    Preserves intentional unchecks within existing resources; fills gaps when
    new optional-module resources (e.g. documents) are added to the catalog.
    """
    seed_role_permission_defaults()
    defaults_by_slug = {}
    for row in RolePermissionDefault.objects.select_related('permission'):
        if not row.permission.is_active:
            continue
        defaults_by_slug.setdefault(row.role_slug, []).append(row.permission)

    # Prefer live RolePermission rows so synthetic vs central role ids both work
    role_ids = (
        RolePermission.objects.filter(company=company)
        .values_list('central_role_id', flat=True)
        .distinct()
    )
    role_meta = {}
    if roles is not None:
        for role in roles:
            try:
                rid = uuid.UUID(str(role['id']))
            except (TypeError, ValueError, KeyError):
                continue
            role_meta[rid] = role

    created = 0
    for role_id in role_ids:
        existing = list(
            RolePermission.objects.filter(
                company=company, central_role_id=role_id
            ).select_related('permission')
        )
        if not existing:
            continue

        meta = role_meta.get(role_id) or {}
        mapped = get_hardcoded_role_for(company, role_id)
        slug = normalize_role_slug(
            mapped or (meta.get('slug') or existing[0].role_slug or '')
        )
        name = meta.get('name') or existing[0].role_name or slug
        owned_resources = {rp.permission.resource for rp in existing}
        owned_codes = {rp.permission.code for rp in existing}

        template = defaults_by_slug.get(slug, [])
        if not template and slug == 'admin':
            template = list(Permission.objects.filter(is_active=True))

        added_for_role = 0
        for perm in template:
            if perm.resource in owned_resources:
                continue
            if perm.code in owned_codes:
                continue
            RolePermission.objects.create(
                company=company,
                central_role_id=role_id,
                role_slug=slug,
                role_name=name,
                permission=perm,
            )
            owned_codes.add(perm.code)
            added_for_role += 1
            created += 1
        if added_for_role:
            invalidate_role_permission_cache(company.id, role_id, slug)
    return created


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


def resolve_role_context(request) -> tuple[Optional[uuid.UUID], str]:
    """Return (central_role_id, role_slug) for the current request/user."""
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        return None, ''

    raw_id = _token_claim(request, 'role_id')
    role_id = None
    if raw_id:
        try:
            role_id = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            role_id = None

    if role_id is None and getattr(user, 'central_role_id', None):
        role_id = user.central_role_id

    role_slug = (
        (_token_claim(request, 'role_slug') or '')
        or getattr(user, 'role_slug', '')
        or getattr(user, 'role', '')
        or ''
    ).strip().lower()

    # Standalone: derive synthetic role id from local role slug
    if role_id is None and user.company_id and role_slug:
        role_id = synthetic_role_id(user.company_id, role_slug)

    return role_id, role_slug


def _load_codes_for_role(company_id, role_id: Optional[uuid.UUID], role_slug: str) -> Set[str]:
    role_slug = normalize_role_slug(role_slug)
    qs = RolePermission.objects.filter(company_id=company_id, permission__is_active=True)
    if role_id:
        by_id = set(
            qs.filter(central_role_id=role_id).values_list('permission__code', flat=True)
        )
        # Explicit central role id: use matrix as-is (including empty).
        # Do not fall back to slug templates — that undoes admin clears.
        if by_id or qs.filter(central_role_id=role_id).exists():
            return by_id
        # Role was never seeded — try mapped hardcoded template defaults.
        if RolePermission.objects.filter(company_id=company_id).exists():
            if RolePermissionAudit.objects.filter(
                company_id=company_id, central_role_id=role_id
            ).exists():
                return set()
            from apps.tenancy.models import Company
            company = Company.objects.filter(pk=company_id).first()
            if company:
                mapped = normalize_role_slug(get_hardcoded_role_for(company, role_id))
                template_slug = mapped or role_slug
                if template_slug:
                    defaults = set(
                        RolePermissionDefault.objects.filter(
                            role_slug=template_slug, permission__is_active=True
                        ).values_list('permission__code', flat=True)
                    )
                    if defaults:
                        return defaults
            return set()
    if role_slug:
        by_slug = set(
            qs.filter(role_slug=role_slug).values_list('permission__code', flat=True)
        )
        if by_slug:
            return by_slug
        # Only use global defaults when company has no matrix yet (standalone bootstrap)
        if not RolePermission.objects.filter(company_id=company_id).exists():
            return set(
                RolePermissionDefault.objects.filter(
                    role_slug=role_slug, permission__is_active=True
                ).values_list('permission__code', flat=True)
            )
        return set()
    return set()


def _load_user_override_sets(company_id, user_id) -> tuple[Set[str], Set[str]]:
    """Return (granted_codes, denied_codes) for a user."""
    grants = set()
    denials = set()
    for row in (
        UserPermissionOverride.objects.filter(
            company_id=company_id,
            user_id=user_id,
            permission__is_active=True,
        ).values('override_type', 'permission__code')
    ):
        if row['override_type'] == UserPermissionOverride.OverrideType.GRANT:
            grants.add(row['permission__code'])
        else:
            denials.add(row['permission__code'])
    return grants, denials


def _resolve_role_codes_for_user(user, company, role_id=None, role_slug: str = '') -> Set[str]:
    """Role-based permission codes for a user (no individual overrides)."""
    if role_id is None:
        role_id = getattr(user, 'central_role_id', None)
    role_slug = normalize_role_slug(
        role_slug
        or getattr(user, 'role_slug', '')
        or getattr(user, 'role', '')
        or ''
    )
    if role_id is None and user.company_id and role_slug:
        role_id = synthetic_role_id(user.company_id, role_slug)

    codes = _load_codes_for_role(user.company_id, role_id, role_slug)

    if not codes and (
        getattr(user, 'role', None) == Role.ADMIN
        or role_slug == 'admin'
        or getattr(user, 'is_superuser', False)
    ):
        codes = set(
            Permission.objects.filter(is_active=True).values_list('code', flat=True)
        )
    return codes


def merge_effective_permissions(role_codes: Set[str], grants: Set[str], denials: Set[str]) -> Set[str]:
    """Apply individual grants and denials on top of role permissions."""
    return (set(role_codes) | set(grants)) - set(denials)


def get_user_permission_breakdown(user, company) -> dict:
    """Return role, individual, and effective permission sets for a user."""
    role_codes = _resolve_role_codes_for_user(user, company)
    grants, denials = _load_user_override_sets(company.id, user.id)
    effective = merge_effective_permissions(role_codes, grants, denials)
    if company:
        from apps.tenancy.module_catalog import filter_permission_codes_for_company
        effective = set(filter_permission_codes_for_company(company, effective))
        role_codes = set(filter_permission_codes_for_company(company, role_codes))
        grants = set(filter_permission_codes_for_company(company, grants))
        denials = set(filter_permission_codes_for_company(company, denials))
    return {
        'user_id': str(user.id),
        'role_permission_codes': sorted(role_codes),
        'granted_codes': sorted(grants),
        'denied_codes': sorted(denials),
        'effective_permission_codes': sorted(effective),
    }


@transaction.atomic
def ensure_role_permissions(company, central_role_id, role_slug: str = '', role_name: str = '') -> int:
    """
    Ensure RolePermission rows exist for a specific central role id.
    Prefers CentralRoleMapping.hardcoded_role template when mapped;
    else RolePermissionDefault by slug (admin gets full catalog if no template).
    Returns number of rows created (0 if already present).
    """
    if not company or not central_role_id:
        return 0
    try:
        role_uuid = uuid.UUID(str(central_role_id))
    except (TypeError, ValueError):
        return 0

    if RolePermission.objects.filter(company=company, central_role_id=role_uuid).exists():
        return 0

    # Role was customized then cleared — do not silently restore defaults.
    if RolePermissionAudit.objects.filter(
        company=company, central_role_id=role_uuid
    ).exists():
        return 0

    seed_role_permission_defaults()
    mapped = get_hardcoded_role_for(company, role_uuid)
    slug = normalize_role_slug(mapped or role_slug or '')
    name = role_name or slug
    perms = list(
        RolePermissionDefault.objects.filter(role_slug=slug).select_related('permission')
    )
    permission_objs = [row.permission for row in perms if row.permission.is_active]
    if not permission_objs and slug == 'admin':
        permission_objs = list(Permission.objects.filter(is_active=True))
    if not permission_objs:
        return 0

    created = 0
    for perm in permission_objs:
        RolePermission.objects.get_or_create(
            company=company,
            central_role_id=role_uuid,
            permission=perm,
            defaults={'role_slug': role_slug or slug, 'role_name': name},
        )
        created += 1
    invalidate_role_permission_cache(company.id, role_uuid, role_slug or slug)
    return created


def resolve_effective_permissions(request) -> Set[str]:
    """
    Effective Zitrflow permission codes for this request.
    Cached briefly; denied empty for non-bootstrap users with no mappings.
    """
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False) or not user.company_id:
        return set()

    # Request-local memo
    cached_attr = getattr(request, '_zitr_permissions', None)
    if cached_attr is not None:
        return cached_attr

    role_id, role_slug = resolve_role_context(request)
    cache_key = perms_cache_key(
        user.company_id, f'user:{user.id}'
    )
    hit = cache.get(cache_key)
    if hit is not None:
        result = set(hit)
        request._zitr_permissions = result
        request.zitr_permissions = result
        return result

    from apps.tenancy.models import Company
    company = Company.objects.filter(pk=user.company_id).first()
    if company:
        if not RolePermission.objects.filter(company_id=user.company_id).exists():
            # Prefer central roles when available so UUIDs match JWT role_id
            central_roles = list_company_roles(company) if company.external_tenant_id else None
            if central_roles and company.external_tenant_id:
                seed_company_rbac(company, roles=central_roles)
            else:
                seed_company_rbac(company)
        if role_id:
            ensure_role_permissions(
                company,
                role_id,
                role_slug=role_slug or getattr(user, 'role_slug', '') or user.role,
                role_name=getattr(user, 'role_name', '') or '',
            )

    role_codes = _resolve_role_codes_for_user(
        user,
        company,
        role_id=role_id,
        role_slug=role_slug or getattr(user, 'role_slug', '') or getattr(user, 'role', ''),
    )
    grants, denials = _load_user_override_sets(user.company_id, user.id)
    codes = merge_effective_permissions(role_codes, grants, denials)

    # Strip optional-module codes the company is not entitled to
    if company:
        from apps.tenancy.module_catalog import filter_permission_codes_for_company
        codes = set(filter_permission_codes_for_company(company, codes))

    cache.set(cache_key, list(codes), timeout=cache_ttl())
    request._zitr_permissions = codes
    request.zitr_permissions = codes
    return codes


def user_has_code(request, *codes: str) -> bool:
    effective = resolve_effective_permissions(request)
    return any(c in effective for c in codes)


def set_role_permissions(
    *,
    company,
    central_role_id: uuid.UUID,
    permission_codes: Iterable[str],
    actor=None,
    role_slug: str = '',
    role_name: str = '',
) -> dict:
    """Replace RolePermission set for a role; write audit + invalidate cache."""
    codes = sorted({c.strip() for c in permission_codes if c and c.strip()})
    perms = list(Permission.objects.filter(code__in=codes, is_active=True))
    found = {p.code for p in perms}
    missing = [c for c in codes if c not in found]
    if missing:
        raise ValueError(f'Unknown or inactive permission codes: {", ".join(missing)}')

    existing = set(
        RolePermission.objects.filter(
            company=company, central_role_id=central_role_id
        ).values_list('permission__code', flat=True)
    )
    new_set = set(found)
    added = sorted(new_set - existing)
    removed = sorted(existing - new_set)

    with transaction.atomic():
        RolePermission.objects.filter(
            company=company, central_role_id=central_role_id
        ).delete()
        RolePermission.objects.bulk_create([
            RolePermission(
                company=company,
                central_role_id=central_role_id,
                role_slug=role_slug,
                role_name=role_name,
                permission=p,
            )
            for p in perms
        ])
        if added or removed:
            RolePermissionAudit.objects.create(
                company=company,
                central_role_id=central_role_id,
                role_slug=role_slug,
                actor=actor,
                added_codes=added,
                removed_codes=removed,
            )

    invalidate_role_permission_cache(company.id, central_role_id, role_slug)
    return {'added': added, 'removed': removed, 'permission_codes': sorted(new_set)}


def _filter_codes_for_company(company, codes: Iterable[str]) -> list[str]:
    from apps.tenancy.module_catalog import resource_allowed
    filtered = []
    for code in codes:
        parts = str(code).split('.')
        if len(parts) == 3 and parts[0] == 'zitrflow' and parts[2] in (
            'view', 'create', 'update', 'delete'
        ):
            if not resource_allowed(company, parts[1]):
                continue
        filtered.append(code)
    return filtered


@transaction.atomic
def set_user_permission_overrides(
    *,
    company,
    user,
    granted_codes: Iterable[str],
    denied_codes: Iterable[str],
    actor=None,
) -> dict:
    """Replace individual user permission grants/denials; write audit + invalidate cache."""
    grants = sorted({c.strip() for c in granted_codes if c and c.strip()})
    denials = sorted({c.strip() for c in denied_codes if c and c.strip()})

    overlap = set(grants) & set(denials)
    if overlap:
        raise ValueError(
            f'Permission cannot be both granted and denied: {", ".join(sorted(overlap))}'
        )

    all_codes = grants + denials
    perms = list(Permission.objects.filter(code__in=all_codes, is_active=True))
    found = {p.code: p for p in perms}
    missing = [c for c in all_codes if c not in found]
    if missing:
        raise ValueError(f'Unknown or inactive permission codes: {", ".join(missing)}')

    grants = _filter_codes_for_company(company, grants)
    denials = _filter_codes_for_company(company, denials)

    existing_grants = set(
        UserPermissionOverride.objects.filter(
            company=company, user=user,
            override_type=UserPermissionOverride.OverrideType.GRANT,
        ).values_list('permission__code', flat=True)
    )
    existing_denials = set(
        UserPermissionOverride.objects.filter(
            company=company, user=user,
            override_type=UserPermissionOverride.OverrideType.DENY,
        ).values_list('permission__code', flat=True)
    )
    new_grants = set(grants)
    new_denials = set(denials)

    granted_added = sorted(new_grants - existing_grants)
    granted_removed = sorted(existing_grants - new_grants)
    denied_added = sorted(new_denials - existing_denials)
    denied_removed = sorted(existing_denials - new_denials)

    UserPermissionOverride.objects.filter(company=company, user=user).delete()
    rows = []
    for code in grants:
        rows.append(UserPermissionOverride(
            company=company,
            user=user,
            permission=found[code],
            override_type=UserPermissionOverride.OverrideType.GRANT,
        ))
    for code in denials:
        rows.append(UserPermissionOverride(
            company=company,
            user=user,
            permission=found[code],
            override_type=UserPermissionOverride.OverrideType.DENY,
        ))
    if rows:
        UserPermissionOverride.objects.bulk_create(rows)

    if granted_added or granted_removed or denied_added or denied_removed:
        UserPermissionAudit.objects.create(
            company=company,
            user=user,
            actor=actor,
            granted_added=granted_added,
            granted_removed=granted_removed,
            denied_added=denied_added,
            denied_removed=denied_removed,
        )

    invalidate_user_permission_cache(company.id, user.id)
    breakdown = get_user_permission_breakdown(user, company)
    return {
        'granted_added': granted_added,
        'granted_removed': granted_removed,
        'denied_added': denied_added,
        'denied_removed': denied_removed,
        **breakdown,
    }


def fetch_central_roles(tenant_id: str) -> list[dict]:
    """
    Fetch roles for a tenant from the central User/Auth service.
    Returns [] when CENTRAL_AUTH_URL is unset or the call fails.
    """
    from apps.tenancy.http_unix import http_json

    base = (
        getattr(settings, 'CENTRAL_AUTH_INTERNAL_URL', None)
        or getattr(settings, 'CENTRAL_AUTH_URL', None)
        or ''
    ).rstrip('/')
    if not base or not tenant_id:
        return []
    key = getattr(settings, 'ERP_INTERNAL_KEY', None) or settings.SECRET_KEY
    data = http_json(
        base,
        'GET',
        f'/api/v1/internal/companies/{tenant_id}/roles/',
        headers={'X-ERP-Internal-Key': key},
        timeout=5,
    )
    if data is None:
        return []
    if isinstance(data, dict) and 'results' in data:
        data = data['results']
    return list(data or [])


def list_company_roles(company) -> list[dict]:
    """
    Roles available for RBAC UI: prefer central API, else distinct RolePermission
    rows / built-in slugs. Includes hardcoded_role mapping when configured.
    """
    mapping_by_id = {
        str(m.central_role_id): m
        for m in CentralRoleMapping.objects.filter(company=company)
    }

    def _attach(role_dict):
        mid = str(role_dict['id'])
        m = mapping_by_id.get(mid)
        role_dict['hardcoded_role'] = m.hardcoded_role if m else ''
        role_dict['hardcoded_role_label'] = (
            dict(HARDCODED_ROLE_CHOICES).get(m.hardcoded_role, '') if m else ''
        )
        return role_dict

    roles = []
    if company.external_tenant_id:
        roles = fetch_central_roles(str(company.external_tenant_id))
    if roles:
        return [
            _attach({
                'id': str(r.get('id')),
                'slug': (r.get('slug') or '').lower(),
                'name': r.get('name') or r.get('slug') or '',
                'is_system': bool(r.get('is_system', False)),
                'is_active': bool(r.get('is_active', True)),
            })
            for r in roles
            if r.get('id')
        ]

    # From existing assignments
    seen = {}
    for row in (
        RolePermission.objects.filter(company=company)
        .values('central_role_id', 'role_slug', 'role_name')
        .distinct()
    ):
        rid = str(row['central_role_id'])
        seen[rid] = _attach({
            'id': rid,
            'slug': row['role_slug'],
            'name': row['role_name'] or row['role_slug'],
            'is_system': row['role_slug'] in {c.value for c in Role},
            'is_active': True,
        })
    if seen:
        return list(seen.values())

    # Built-in fallback
    return [
        _attach({
            'id': str(synthetic_role_id(company.id, slug)),
            'slug': slug,
            'name': label,
            'is_system': True,
            'is_active': True,
        })
        for slug, label in Role.choices
    ]


VALID_HARDCODED_ROLES = {c[0] for c in HARDCODED_ROLE_CHOICES}


def get_hardcoded_role_for(company, central_role_id) -> str:
    """Return mapped hardcoded template slug, or '' if not mapped."""
    if not company or not central_role_id:
        return ''
    try:
        rid = uuid.UUID(str(central_role_id))
    except (TypeError, ValueError):
        return ''
    row = CentralRoleMapping.objects.filter(
        company=company, central_role_id=rid
    ).only('hardcoded_role').first()
    return row.hardcoded_role if row else ''


@transaction.atomic
def map_central_role_to_hardcoded(
    *,
    company,
    central_role_id: uuid.UUID,
    hardcoded_role: str,
    role_slug: str = '',
    role_name: str = '',
    actor=None,
    reseed_permissions: bool = True,
) -> dict:
    """
    Map a User-service role onto a Zitrflow hardcoded role type and (by default)
    replace RolePermission rows with that type's default template.
    """
    hardcoded_role = (hardcoded_role or '').strip().lower()
    if hardcoded_role not in VALID_HARDCODED_ROLES:
        raise ValueError(
            f'Invalid hardcoded_role. Choose one of: {", ".join(sorted(VALID_HARDCODED_ROLES))}'
        )

    seed_role_permission_defaults()
    mapping, _ = CentralRoleMapping.objects.update_or_create(
        company=company,
        central_role_id=central_role_id,
        defaults={
            'hardcoded_role': hardcoded_role,
            'role_slug': role_slug or '',
            'role_name': role_name or '',
        },
    )

    result = {
        'central_role_id': str(central_role_id),
        'hardcoded_role': mapping.hardcoded_role,
        'role_slug': mapping.role_slug,
        'role_name': mapping.role_name,
        'permission_codes': [],
        'reseeding': reseed_permissions,
    }

    if reseed_permissions:
        codes = list(
            RolePermissionDefault.objects.filter(
                role_slug=hardcoded_role, permission__is_active=True
            ).values_list('permission__code', flat=True)
        )
        if not codes and hardcoded_role == 'admin':
            codes = list(Permission.objects.filter(is_active=True).values_list('code', flat=True))
        seeded = set_role_permissions(
            company=company,
            central_role_id=central_role_id,
            permission_codes=codes,
            actor=actor,
            role_slug=role_slug or hardcoded_role,
            role_name=role_name or hardcoded_role,
        )
        result['permission_codes'] = seeded['permission_codes']
        result['added'] = seeded.get('added', [])
        result['removed'] = seeded.get('removed', [])
    else:
        result['permission_codes'] = sorted(
            RolePermission.objects.filter(
                company=company, central_role_id=central_role_id
            ).values_list('permission__code', flat=True)
        )

    invalidate_role_permission_cache(company.id, central_role_id, role_slug or hardcoded_role)
    return result
