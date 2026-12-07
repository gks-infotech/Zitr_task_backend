"""
Schema tenancy middleware for the unified Zitr Task multi-tenant app.

Resolution order:
1. Public paths (platform admin, internal S2S, swagger, static) → ``public``
2. Explicit ``X-Tenant-Schema`` / ``X-Schema-Name`` header
3. Host / subdomain → Domain row (django-tenants) — primary multi-tenant path
4. Optional standalone pin (local single-schema fallback only)
5. Else stay on ``public`` until a tenant context is established
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.db import connection
from django.http import JsonResponse
from django_tenants.middleware.main import TenantMainMiddleware

from apps.tenancy.middleware import TenantMiddleware as CompanyContextMiddleware

logger = logging.getLogger(__name__)

_PUBLIC_PATH_PREFIXES = (
    '/api/v1/platform/',
    '/api/v1/internal/',
    '/media/',
    '/static/',
    '/health',
    '/swagger',
    '/redoc',
    '/admin/',
)


def _is_public_path(path: str) -> bool:
    path = path or ''
    return any(path.startswith(p) for p in _PUBLIC_PATH_PREFIXES)


def _try_activate_schema(schema_name: str):
    from apps.tenants.models import Client
    from apps.tenants.services import activate_client, sanitize_schema_name

    client = Client.objects.filter(
        schema_name=sanitize_schema_name(schema_name),
        is_active=True,
    ).first()
    if client:
        activate_client(client)
        return client
    return None


class SchemaTenantMiddleware(TenantMainMiddleware):
    """Subdomain / host first; optional standalone schema fallback for local dev."""

    def hostname_from_request(self, request):
        tenant_host = request.META.get('HTTP_X_TENANT_HOST')
        if tenant_host:
            return tenant_host.split(':')[0].lower().strip()
        return super().hostname_from_request(request)

    def process_request(self, request):
        path = request.path or ''

        if _is_public_path(path):
            connection.set_schema_to_public()
            request.tenant = None
            return None

        # Explicit schema header always wins
        schema_header = (
            request.META.get('HTTP_X_TENANT_SCHEMA')
            or request.META.get('HTTP_X_SCHEMA_NAME')
            or ''
        ).strip().lower()
        if schema_header:
            client = _try_activate_schema(schema_header)
            if client:
                request.tenant = client
                return None

        # Primary multi-tenant path: subdomain / Domain host mapping
        try:
            return super().process_request(request)
        except Exception as exc:
            logger.debug('Domain tenant resolve failed (%s)', exc)

        # Local single-schema fallback (dev only) — never overrides a real subdomain hit
        allow_standalone = getattr(settings, 'ALLOW_STANDALONE_LOGIN', False)
        pin_standalone = getattr(settings, 'STANDALONE_SCHEMA_FALLBACK', True)
        if allow_standalone and pin_standalone and path.startswith('/api/'):
            standalone = getattr(settings, 'STANDALONE_SCHEMA_NAME', 'club')
            client = _try_activate_schema(standalone)
            if client:
                request.tenant = client
                return None

        connection.set_schema_to_public()
        request.tenant = None
        if path.startswith('/api/'):
            return None
        return JsonResponse(
            {
                'detail': 'Tenant not found for this host.',
                'code': 'tenant_not_found',
            },
            status=404,
        )


class CombinedTenantMiddleware:
    """Schema activation first, then company/branch request context."""

    def __init__(self, get_response):
        company_mw = CompanyContextMiddleware(get_response)
        self.schema_mw = SchemaTenantMiddleware(company_mw)

    def __call__(self, request):
        return self.schema_mw(request)
