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
    sanitize_schema_name,
)


def activate_standalone_schema(request=None) -> bool:
    """
    Activate STANDALONE_SCHEMA_NAME (or X-Tenant-Schema header) for local auth.
    Returns True if a client was activated.
    """
    schema = ''
    if request is not None:
        schema = (
            request.META.get('HTTP_X_TENANT_SCHEMA')
            or request.META.get('HTTP_X_SCHEMA_NAME')
            or ''
        ).strip()
    if not schema:
        schema = getattr(settings, 'STANDALONE_SCHEMA_NAME', 'club')
    schema = sanitize_schema_name(schema)
    activate_public()
    client = get_client_by_schema(schema)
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
