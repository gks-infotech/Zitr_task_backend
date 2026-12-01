"""
Pull organization hierarchy into tenancy.Branch mirrors.

Primary source: JWT claims (org_units / branch_ids) — works without HTTP.
Secondary: User-service internal organization API when available.
"""
from __future__ import annotations

import logging
import uuid

from django.core.cache import cache

from apps.tenancy.branch_scope import ensure_branch_mirrors, parse_uuid, _token_claim
from apps.tenancy.http_unix import http_json

logger = logging.getLogger(__name__)

PULL_CACHE_TTL = 30


def _central_auth_base() -> str:
    from django.conf import settings
    return (
        getattr(settings, 'CENTRAL_AUTH_INTERNAL_URL', None)
        or getattr(settings, 'CENTRAL_AUTH_URL', None)
        or ''
    ).rstrip('/')


def _internal_key() -> str:
    from django.conf import settings
    return getattr(settings, 'ERP_INTERNAL_KEY', None) or settings.SECRET_KEY


def _apply_units_to_company(company, units: list, multiple: bool) -> int:
    external_ids: list[uuid.UUID] = []
    names: dict = {}
    meta: dict = {}
    for unit in units or []:
        if not isinstance(unit, dict):
            continue
        ext = parse_uuid(unit.get('external_id'))
        if not ext:
            continue
        key = str(ext)
        external_ids.append(ext)
        names[key] = unit.get('name') or f'Unit {key[:8]}'
        meta[key] = {
            'code': unit.get('code') or '',
            'unit_type': unit.get('unit_type') or 'branch',
            'name': names[key],
            'parent_external_id': unit.get('parent_external_id'),
        }

    if external_ids:
        ensure_branch_mirrors(company, external_ids, names=names, meta=meta)

    prefs = dict(company.preferences or {})
    prefs['multiple_branches_enabled'] = multiple
    company.preferences = prefs
    company.save(update_fields=['preferences', 'updated_at'])
    return len(external_ids)


def sync_branches_from_jwt(request, company) -> bool:
    """
    Mirror org units from JWT claims onto the company.
    Returns whether multiple-branch mode is active for this token/company.
    """
    if company is None:
        return False

    multi_claim = _token_claim(request, 'multiple_branches_enabled')
    if multi_claim is None:
        multiple = bool((company.preferences or {}).get('multiple_branches_enabled'))
    else:
        multiple = bool(multi_claim) and str(multi_claim).lower() not in ('0', 'false', 'none')

    raw_units = _token_claim(request, 'org_units') or []
    if not isinstance(raw_units, (list, tuple)):
        raw_units = []

    if raw_units:
        _apply_units_to_company(company, list(raw_units), multiple)
        return multiple

    # Fallback: create bare mirrors from branch_ids alone
    raw_ids = _token_claim(request, 'branch_ids') or []
    if not isinstance(raw_ids, (list, tuple)):
        raw_ids = []
    units = [{'external_id': str(x), 'name': f'Unit {str(x)[:8]}', 'unit_type': 'branch'} for x in raw_ids]
    if units:
        # access_scope=branch implies multi-branch mode even if claim missing
        access_scope = (str(_token_claim(request, 'access_scope') or '')).strip().lower()
        if access_scope == 'branch':
            multiple = True
        _apply_units_to_company(company, units, multiple)
    elif multiple:
        prefs = dict(company.preferences or {})
        prefs['multiple_branches_enabled'] = True
        company.preferences = prefs
        company.save(update_fields=['preferences', 'updated_at'])

    return multiple


def fetch_central_organization(company) -> dict | None:
    tenant_id = getattr(company, 'external_tenant_id', None)
    base = _central_auth_base()
    if not base or not tenant_id:
        return None
    return http_json(
        base,
        'GET',
        f'/api/v1/internal/companies/{tenant_id}/organization/',
        headers={'X-ERP-Internal-Key': _internal_key()},
        timeout=5,
    )


def refresh_company_branches_from_central(company, *, force: bool = False) -> bool:
    """
    Upsert Branch mirrors from User-service org units (HTTP).
    Returns True when multiple_branches_enabled is active for this company.
    """
    if company is None:
        return False

    cache_key = f'zitr_branches_pull:{company.id}'
    if not force:
        hit = cache.get(cache_key)
        if hit is not None:
            return bool(hit)

    data = fetch_central_organization(company)
    if data is None:
        prefs = company.preferences or {}
        enabled = bool(prefs.get('multiple_branches_enabled'))
        cache.set(cache_key, enabled, timeout=PULL_CACHE_TTL)
        return enabled

    multiple = bool(data.get('multiple_branches_enabled'))
    count = _apply_units_to_company(company, data.get('units') or [], multiple)
    cache.set(cache_key, multiple, timeout=PULL_CACHE_TTL)
    logger.info(
        'Company %s org HTTP sync: multiple=%s units=%s',
        company.id, multiple, count,
    )
    return multiple
