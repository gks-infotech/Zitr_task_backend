"""
Pull / apply product feature entitlements from the central User service.
Used when push-sync fails so /auth/me/ still reflects Platform Admin allocations.
Supports HTTPS and gunicorn unix sockets.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.core.cache import cache

from apps.tenancy.http_unix import http_json
from apps.tenancy.module_catalog import effective_modules, OPTIONAL_FEATURES

logger = logging.getLogger(__name__)

PULL_CACHE_TTL = 60
ENTITLEMENT_CACHE_TTL = 60


def _central_auth_base() -> str:
    return (
        getattr(settings, 'CENTRAL_AUTH_INTERNAL_URL', None)
        or getattr(settings, 'CENTRAL_AUTH_URL', None)
        or ''
    ).rstrip('/')


def _internal_key() -> str:
    return getattr(settings, 'ERP_INTERNAL_KEY', None) or settings.SECRET_KEY


def modules_cache_key(company_id) -> str:
    return f'zitr_modules_pull:{company_id}'


def entitlement_cache_key(tenant_id: str) -> str:
    return f'zitr_entitlement:{tenant_id}'


def fetch_central_product_entitlement(tenant_id: str, *, use_cache: bool = True) -> dict | None:
    """
    Pull product license + modules from User service.
    Returns dict with product_enabled / enabled_modules, or None on failure.
    """
    if not tenant_id:
        return None
    cache_key = entitlement_cache_key(str(tenant_id))
    if use_cache:
        hit = cache.get(cache_key)
        if hit is not None:
            return hit if hit != '__none__' else None

    base = _central_auth_base()
    if not base:
        return None
    data = http_json(
        base,
        'GET',
        f'/api/v1/internal/companies/{tenant_id}/modules/',
        headers={'X-ERP-Internal-Key': _internal_key()},
        timeout=3,
    )
    if data is None or not isinstance(data, dict):
        if use_cache:
            cache.set(cache_key, '__none__', timeout=10)
        return None
    if use_cache:
        cache.set(cache_key, data, timeout=ENTITLEMENT_CACHE_TTL)
    return data


def fetch_central_enabled_modules(tenant_id: str) -> list[str] | None:
    data = fetch_central_product_entitlement(tenant_id)
    if data is None:
        return None
    if data.get('product_enabled') is False:
        return []
    modules = data.get('enabled_modules')
    if isinstance(modules, list):
        return [str(m) for m in modules]
    optional = data.get('optional_features') or []
    return effective_modules(list(optional) if isinstance(optional, list) else [])


def apply_entitlement_payload(company, payload: dict) -> list[str]:
    """Apply a prefetched entitlement payload to the company and cache the result."""
    product_enabled = bool(payload.get('product_enabled', True))
    if not product_enabled:
        modules: list[str] = []
        update_fields = []
        if list(company.enabled_modules or []) != modules:
            company.enabled_modules = modules
            update_fields.append('enabled_modules')
        if company.is_active:
            company.is_active = False
            update_fields.append('is_active')
        if update_fields:
            update_fields.append('updated_at')
            company.save(update_fields=update_fields)
        cache.set(modules_cache_key(company.id), modules, timeout=PULL_CACHE_TTL)
        return modules

    modules_raw = payload.get('enabled_modules')
    if isinstance(modules_raw, list):
        optional = [m for m in modules_raw if m in OPTIONAL_FEATURES]
    else:
        optional = [m for m in (payload.get('optional_features') or []) if m in OPTIONAL_FEATURES]
    modules = effective_modules(optional)

    update_fields = []
    if list(company.enabled_modules or []) != modules:
        company.enabled_modules = modules
        update_fields.append('enabled_modules')
    if not company.is_active:
        company.is_active = True
        update_fields.append('is_active')
    if update_fields:
        update_fields.append('updated_at')
        company.save(update_fields=update_fields)
        logger.info(
            'Company %s modules refreshed from central: %s optional (product_enabled=%s)',
            company.id, len(optional), product_enabled,
        )

    cache.set(modules_cache_key(company.id), modules, timeout=PULL_CACHE_TTL)
    return modules


def refresh_company_modules_from_central(
    company,
    *,
    force: bool = False,
    payload: dict | None = None,
) -> list[str]:
    if company is None:
        return []

    tenant_id = getattr(company, 'external_tenant_id', None)
    if not tenant_id:
        stored = list(company.enabled_modules or [])
        return stored

    cache_key = modules_cache_key(company.id)
    if not force and payload is None:
        hit = cache.get(cache_key)
        if hit is not None:
            return list(hit)

    if payload is None:
        payload = fetch_central_product_entitlement(str(tenant_id))
    if payload is None:
        stored = list(company.enabled_modules or [])
        cache.set(cache_key, stored, timeout=PULL_CACHE_TTL)
        return stored

    return apply_entitlement_payload(company, payload)
