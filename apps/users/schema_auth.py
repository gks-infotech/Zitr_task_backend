"""
Standalone auth helpers that activate the local company schema before
JWT login / password reset (users live only inside tenant schemas).
"""
from __future__ import annotations

from django.conf import settings
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView, TokenBlacklistView

from apps.tenants.services import (
    activate_client,
    activate_public,
    get_client_by_schema,
    resolve_active_client,
    sanitize_schema_name,
)


def activate_standalone_schema(request=None) -> bool:
    """
    Activate the tenant schema for auth endpoints (login, refresh, logout,
    password reset).

    Resolution order:
    1. Active tenant already resolved on ``request.tenant`` by middleware.
    2. ``X-Tenant-Schema`` / ``X-Schema-Name`` (matches schema_name or subdomain)
       and ``X-Tenant-Host`` / request Host (matches Domain or subdomain).
    3. ``STANDALONE_SCHEMA_NAME`` fallback when no explicit tenant was found.
    """
    if request is not None:
        existing = getattr(request, 'tenant', None)
        if existing and getattr(existing, 'is_active', False) and getattr(existing, 'schema_name', '') != 'public':
            activate_client(existing)
            return True

        schema_header = (
            request.META.get('HTTP_X_TENANT_SCHEMA')
            or request.META.get('HTTP_X_SCHEMA_NAME')
            or ''
        ).strip()
        host_header = (request.META.get('HTTP_X_TENANT_HOST') or '').strip()
        if not host_header:
            try:
                host_header = request.get_host()
            except Exception:
                host_header = ''

        client = resolve_active_client(
            schema_or_slug=schema_header or None,
            host=host_header or None,
        )
        if client:
            activate_client(client)
            request.tenant = client
            return True

    fallback = sanitize_schema_name(getattr(settings, 'STANDALONE_SCHEMA_NAME', 'club'))
    activate_public()
    client = get_client_by_schema(fallback)
    if not client or not client.is_active:
        return False
    activate_client(client)
    if request is not None:
        request.tenant = client
    return True


class SchemaTokenObtainPairView(TokenObtainPairView):
    """Login against the standalone/local company schema."""

    def post(self, request, *args, **kwargs):
        if not activate_standalone_schema(request):
            from rest_framework.response import Response
            return Response(
                {
                    'detail': (
                        'Standalone company schema is not provisioned. '
                        'Run: python manage.py bootstrap_schema_tenancy'
                    ),
                },
                status=503,
            )
        return super().post(request, *args, **kwargs)


class SchemaTokenRefreshView(TokenRefreshView):
    """Refresh tokens against the standalone company schema (blacklist tables)."""

    def post(self, request, *args, **kwargs):
        activate_standalone_schema(request)
        return super().post(request, *args, **kwargs)


class SchemaTokenBlacklistView(TokenBlacklistView):
    """Logout / blacklist against the standalone company schema."""

    def post(self, request, *args, **kwargs):
        activate_standalone_schema(request)
        return super().post(request, *args, **kwargs)
