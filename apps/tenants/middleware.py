"""
Schema tenancy middleware for Zitr Task.

- Internal S2S paths stay on public (Client registry).
- Standalone mode: auto-activate STANDALONE_SCHEMA_NAME so local login
  and JWT /me work without an SSO portal.
- Integrated / SSO mode: start public; ERPJWTAuthentication activates the
  company schema from JWT tenant_id / schema_name.
- Optional X-Tenant-Schema / X-Tenant-Host for explicit resolution.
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
    """
    Host/X-Tenant-Host resolution when possible; standalone fallback schema;
    otherwise public until SSO JWT activates the tenant.
    """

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

        # Standalone ONLY: pin API traffic to STANDALONE_SCHEMA_NAME.
        # Never auto-pin when ERP_AUTH_MODE=integrated — JWT must select the
        # company schema (prod multi-tenant). Mis-set ALLOW_STANDALONE_LOGIN
        # must not force every request into the local "club" schema.
        erp_integrated = getattr(settings, 'ERP_INTEGRATED', False)
        allow_standalone = getattr(settings, 'ALLOW_STANDALONE_LOGIN', False)
        sso_only = getattr(settings, 'SSO_ENFORCE_ONLY', False)
        if (
            not erp_integrated
            and allow_standalone
            and not sso_only
            and path.startswith('/api/')
        ):
            standalone = getattr(settings, 'STANDALONE_SCHEMA_NAME', 'club')
            client = _try_activate_schema(standalone)
            if client:
                request.tenant = client
                return None
            connection.set_schema_to_public()
            request.tenant = None
            return None

        try:
            return super().process_request(request)
        except Exception as exc:
            logger.debug('Domain tenant resolve failed (%s); using public until JWT', exc)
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
