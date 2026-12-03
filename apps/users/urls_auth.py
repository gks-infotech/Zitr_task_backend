from django.conf import settings
from django.urls import path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from .schema_auth import (
    SchemaTokenObtainPairView,
    SchemaTokenRefreshView,
    SchemaTokenBlacklistView,
)
from .views import RegisterView, me, PasswordResetRequestView, PasswordResetConfirmView


def _standalone_login_allowed() -> bool:
    """
    Local login is allowed until SSO portal is enforced.
    Blocked when SSO_ENFORCE_ONLY or ALLOW_STANDALONE_LOGIN is false.
    """
    if getattr(settings, 'SSO_ENFORCE_ONLY', False):
        return False
    return bool(getattr(settings, 'ALLOW_STANDALONE_LOGIN', not getattr(settings, 'ERP_INTEGRATED', True)))


class AuthDisabledView(APIView):
    """Returned when standalone auth is disabled (SSO-only mode)."""
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        return Response(
            {
                'detail': (
                    'Direct login is disabled. Sign in through the SSO portal '
                    'and open Zitr Task with that session.'
                ),
                'erp_auth_mode': getattr(settings, 'ERP_AUTH_MODE', 'integrated'),
                'allow_standalone_login': False,
                'sso_enforce_only': True,
            },
            status=403,
        )

    def get(self, request, *args, **kwargs):
        return self.post(request, *args, **kwargs)


if _standalone_login_allowed():
    urlpatterns = [
        path('register/', RegisterView.as_view(), name='auth-register'),
        path('login/', SchemaTokenObtainPairView.as_view(), name='auth-login'),
        path('refresh/', SchemaTokenRefreshView.as_view(), name='auth-refresh'),
        path('logout/', SchemaTokenBlacklistView.as_view(), name='auth-logout'),
        path('password-reset/', PasswordResetRequestView.as_view(), name='auth-password-reset'),
        path(
            'password-reset/confirm/',
            PasswordResetConfirmView.as_view(),
            name='auth-password-reset-confirm',
        ),
        path('me/', me, name='auth-me'),
    ]
else:
    urlpatterns = [
        path('register/', AuthDisabledView.as_view(), name='auth-register'),
        path('login/', AuthDisabledView.as_view(), name='auth-login'),
        path('refresh/', AuthDisabledView.as_view(), name='auth-refresh'),
        path('logout/', AuthDisabledView.as_view(), name='auth-logout'),
        path('password-reset/', AuthDisabledView.as_view(), name='auth-password-reset'),
        path('password-reset/confirm/', AuthDisabledView.as_view(), name='auth-password-reset-confirm'),
        path('me/', me, name='auth-me'),
    ]
