"""
Schema provisioning and activation helpers for Zitr Task multi-tenancy.
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from typing import Optional, TYPE_CHECKING

from django.conf import settings
from django.db import connection
from django.utils.text import slugify
from django_tenants.utils import get_public_schema_name, schema_context

from apps.tenants.models import Client, Domain

if TYPE_CHECKING:
    from apps.tenancy.models import Company

logger = logging.getLogger(__name__)

_SCHEMA_MAX = 63


def sanitize_schema_name(raw: str, *, fallback: str = 'tenant') -> str:
    """Normalize a schema name to a safe PostgreSQL identifier."""
    value = (raw or '').strip().lower()
    value = value.replace('-', '_')
    value = re.sub(r'[^a-z0-9_]', '_', value)
    value = re.sub(r'_+', '_', value).strip('_')
    if not value or value[0].isdigit():
        value = f'{fallback}_{value}' if value else fallback
    if value in {get_public_schema_name(), 'pg_catalog', 'information_schema'}:
        value = f'{fallback}_{value}'
    return value[:_SCHEMA_MAX]


def schema_name_from_claims(
    *,
    schema_name: str | None = None,
    tenant_name: str | None = None,
    tenant_id: str | None = None,
) -> str:
    if schema_name:
        return sanitize_schema_name(schema_name)
    if tenant_name:
        base = slugify(tenant_name).replace('-', '_') or ''
        return sanitize_schema_name(base, fallback='tenant')
    if tenant_id:
        return sanitize_schema_name(f'tenant_{str(tenant_id)[:12]}')
    return sanitize_schema_name('tenant')


def get_client_by_external_id(external_tenant_id: str) -> Optional[Client]:
    if not external_tenant_id:
        return None
    return Client.objects.filter(external_tenant_id=str(external_tenant_id)).first()


def get_client_by_schema(schema_name: str) -> Optional[Client]:
    if not schema_name:
        return None
    return Client.objects.filter(schema_name=sanitize_schema_name(schema_name)).first()


def resolve_active_client(
    *,
    schema_or_slug: str | None = None,
    host: str | None = None,
) -> Optional[Client]:
    """
    Resolve an active tenant Client in public from a schema name, subdomain slug,
    or full request hostname.
    """
    activate_public()

    raw_schema = (schema_or_slug or '').strip().lower()
    if raw_schema:
        sanitized = sanitize_schema_name(raw_schema)
        client = Client.objects.filter(schema_name=sanitized, is_active=True).first()
        if client:
            return client
        slug_dash = raw_schema.replace('_', '-')
        client = Client.objects.filter(subdomain__iexact=slug_dash, is_active=True).first()
        if client:
            return client
        if slug_dash != raw_schema:
            client = Client.objects.filter(subdomain__iexact=raw_schema, is_active=True).first()
            if client:
                return client

    raw_host = (host or '').split(':')[0].strip().lower()
    if raw_host:
        domain = (
            Domain.objects.select_related('tenant')
            .filter(domain__iexact=raw_host, tenant__is_active=True)
            .first()
        )
        if domain and domain.tenant:
            return domain.tenant
        if '.' in raw_host:
            label = raw_host.split('.')[0]
            if label and label not in {'www', 'localhost', 'erp', 'public'}:
                client = (
                    Client.objects.filter(subdomain__iexact=label, is_active=True).first()
                    or Client.objects.filter(
                        schema_name=sanitize_schema_name(label),
                        is_active=True,
                    ).first()
                )
                if client:
                    return client

    return None


def activate_client(client: Client) -> Client:
    connection.set_tenant(client)
    return client


def activate_public() -> None:
    connection.set_schema_to_public()


@contextmanager
def tenant_context(client: Client):
    with schema_context(client.schema_name):
        yield client


def ensure_domain_for_client(client: Client, domain_name: str | None = None) -> Domain:
    """
    Ensure a primary Domain row for the client.

    Prefer ``client.subdomain`` + PUBLIC_TENANT_DOMAIN (e.g. acme.localhost).
    ``domain_name`` may be a full host (acme.example.com) or the apex only.
    """
    apex = (getattr(settings, 'PUBLIC_TENANT_DOMAIN', '') or 'localhost').strip().lower().split(':')[0]
    raw = (domain_name or '').strip().lower().split(':')[0]
    sub = (getattr(client, 'subdomain', None) or '').strip().lower() or None
    label = sub or (client.schema_name or '').replace('_', '-')

    if raw and '.' in raw and not raw.endswith(f'.{apex}') and raw != apex:
        # Explicit full host provided (e.g. custom domain)
        host = raw
    elif raw and raw != apex and (raw.startswith(f'{label}.') or (sub and raw.startswith(f'{sub}.'))):
        host = raw
    elif raw and raw != apex and '.' in raw:
        host = raw
    elif label:
        host = f'{label}.{apex}'
    else:
        host = apex or 'localhost'
    host = host[:253]
    domain, _ = Domain.objects.get_or_create(
        domain=host,
        defaults={'tenant': client, 'is_primary': True},
    )
    if domain.tenant_id != client.id:
        domain.tenant = client
        domain.is_primary = True
        domain.save(update_fields=['tenant', 'is_primary', 'updated_at'])
    elif not domain.is_primary:
        domain.is_primary = True
        domain.save(update_fields=['is_primary', 'updated_at'])
    if sub and not client.subdomain:
        client.subdomain = sub
        client.save(update_fields=['subdomain', 'updated_at'])
    return domain


def create_client_schema(client: Client, *, run_migrations: bool = True) -> None:
    client.create_schema(check_if_exists=True)
    if run_migrations:
        from django.core.management import call_command
        call_command(
            'migrate_schemas',
            schema_name=client.schema_name,
            interactive=False,
            verbosity=1,
        )


def ensure_company_in_schema(
    client: Client,
    *,
    name: str | None = None,
    enabled_modules=None,
) -> Company:
    """
    Ensure the in-schema Company profile exists.
    Caller must already be inside client.schema_name (or use provision_tenant).
    """
    from apps.tenancy.models import Company
    from apps.tenancy.module_catalog import CORE_FEATURES

    company = Company.objects.order_by('created_at').first()
    display_name = (name or client.name or client.schema_name).strip()
    modules = enabled_modules
    if modules is None:
        modules = list(client.enabled_modules or []) or list(CORE_FEATURES)

    if company:
        changed = []
        if display_name and company.name != display_name:
            company.name = display_name
            changed.append('name')
        if client.external_tenant_id and company.external_tenant_id != client.external_tenant_id:
            company.external_tenant_id = client.external_tenant_id
            changed.append('external_tenant_id')
        if list(company.enabled_modules or []) != list(modules):
            company.enabled_modules = list(modules)
            changed.append('enabled_modules')
        if not company.is_active and client.is_active:
            company.is_active = True
            changed.append('is_active')
        if changed:
            company.save(update_fields=[*changed, 'updated_at'])
        return company

    base_slug = slugify(display_name) or f'tenant-{client.schema_name}'[:80]
    slug = base_slug
    idx = 1
    while Company.objects.filter(slug=slug).exists():
        slug = f'{base_slug}-{idx}'
        idx += 1

    company = Company.objects.create(
        name=display_name,
        slug=slug,
        external_tenant_id=client.external_tenant_id,
        enabled_modules=list(modules),
        is_active=client.is_active,
    )
    try:
        from apps.rbac.services import seed_company_rbac
        seed_company_rbac(company)
    except Exception:
        logger.exception(
            'RBAC seed failed for company %s in schema %s',
            company.id, client.schema_name,
        )
    return company


def _normalize_modules(enabled_modules) -> list:
    from apps.tenancy.module_catalog import CORE_FEATURES, OPTIONAL_FEATURES, effective_modules

    if enabled_modules is None:
        return list(CORE_FEATURES)
    raw = list(enabled_modules) if isinstance(enabled_modules, (list, tuple)) else []
    has_core = any(m in CORE_FEATURES for m in raw)
    if has_core:
        optional = [m for m in raw if m in OPTIONAL_FEATURES]
        return effective_modules(optional)
    return effective_modules(raw)


def provision_tenant(
    *,
    external_tenant_id: str,
    name: str,
    schema_name: str | None = None,
    enabled_modules=None,
    domain_name: str | None = None,
    run_migrations: bool = True,
) -> tuple[Client, Company, bool]:
    """
    Full onboard: public Client (+ Domain) → create/migrate schema → Company + RBAC.

    Returns (client, company, created_client).
    """
    tenant_id = str(external_tenant_id).strip()
    display = (name or '').strip()
    if not tenant_id or not display:
        raise ValueError('external_tenant_id and name are required')

    modules = _normalize_modules(enabled_modules)
    activate_public()

    client = get_client_by_external_id(tenant_id)
    created = False
    desired_schema = schema_name_from_claims(
        schema_name=schema_name,
        tenant_name=display,
        tenant_id=tenant_id,
    )

    if client:
        changed = []
        if client.name != display:
            client.name = display
            changed.append('name')
        if not client.is_active:
            client.is_active = True
            changed.append('is_active')
        if list(client.enabled_modules or []) != list(modules):
            client.enabled_modules = list(modules)
            changed.append('enabled_modules')
        if changed:
            client.save(update_fields=[*changed, 'updated_at'])
        ensure_domain_for_client(client, domain_name=domain_name)
    else:
        schema = desired_schema
        idx = 1
        while Client.objects.filter(schema_name=schema).exists():
            suffix = f'_{idx}'
            schema = f'{desired_schema[:_SCHEMA_MAX - len(suffix)]}{suffix}'
            idx += 1
        sub = sanitize_schema_name(schema).replace('_', '-')
        client = Client(
            schema_name=schema,
            name=display,
            subdomain=sub if not Client.objects.filter(subdomain=sub).exclude(schema_name=schema).exists() else None,
            external_tenant_id=tenant_id,
            is_active=True,
            enabled_modules=list(modules),
        )
        client.save()
        created = True
        ensure_domain_for_client(client, domain_name=domain_name)

    create_client_schema(client, run_migrations=run_migrations)
    with tenant_context(client):
        company = ensure_company_in_schema(client, name=display, enabled_modules=modules)
    return client, company, created


def sync_client_modules(
    external_tenant_id: str,
    *,
    product_enabled: bool = True,
    enabled_modules=None,
) -> tuple[Optional[Client], Optional[Company], list]:
    """Update Client + in-schema Company module entitlements."""
    activate_public()
    client = get_client_by_external_id(external_tenant_id)
    if not client:
        return None, None, []

    if product_enabled:
        modules = _normalize_modules(enabled_modules)
        client.enabled_modules = modules
        client.is_active = True
        client.save(update_fields=['enabled_modules', 'is_active', 'updated_at'])
    else:
        modules = []
        client.enabled_modules = []
        client.is_active = False
        client.save(update_fields=['enabled_modules', 'is_active', 'updated_at'])

    company = None
    try:
        with tenant_context(client):
            company = ensure_company_in_schema(client, name=client.name, enabled_modules=modules)
            if not product_enabled and company:
                company.is_active = False
                company.enabled_modules = []
                company.save(update_fields=['is_active', 'enabled_modules', 'updated_at'])
    except Exception:
        logger.exception('Failed syncing modules into schema %s', client.schema_name)

    return client, company, modules


def drop_client_and_schema(client: Client) -> None:
    activate_public()
    schema = client.schema_name
    try:
        # django-tenants TenantMixin.delete(force_drop=True) drops schema
        client.delete(force_drop=True)
    except TypeError:
        from django.db import connection as db_conn
        try:
            db_conn.cursor().execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        except Exception:
            logger.exception('Failed dropping schema %s', schema)
        Client.objects.filter(pk=client.pk).delete()
    logger.info('Dropped Zitr Task client schema %s', schema)


def for_each_active_client() -> list[Client]:
    activate_public()
    return list(Client.objects.filter(is_active=True).order_by('id'))


def activate_for_external_tenant(external_tenant_id: str) -> tuple[Client, Company]:
    """
    Resolve Client by SSO tenant id, activate schema, ensure Company.
    Raises Client.DoesNotExist-style ValueError if missing/inactive.
    """
    activate_public()
    client = get_client_by_external_id(str(external_tenant_id))
    if not client:
        raise ValueError('Company not found for external_tenant_id.')
    if not client.is_active:
        raise ValueError('Company is inactive for this tenant.')
    activate_client(client)
    company = ensure_company_in_schema(client)
    return client, company
