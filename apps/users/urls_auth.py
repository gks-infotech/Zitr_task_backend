from django.conf import settings
from django.urls import path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView, TokenBlacklistView

from .views import RegisterView, me, PasswordResetRequestView, PasswordResetConfirmView


class AuthDisabledView(APIView):
    """Standalone auth is disabled when Zitr Task runs in ERP-integrated mode."""
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        return Response(
            {
                'detail': (
                    'Zitr Task authentication is handled by the User service. '
                    'Log in via the ERP tenant portal and call Zitr Task APIs with that JWT.'
                ),
                'erp_auth_mode': getattr(settings, 'ERP_AUTH_MODE', 'integrated'),
            },
            status=403,
        )

    def get(self, request, *args, **kwargs):
        return self.post(request, *args, **kwargs)


if getattr(settings, 'ERP_INTEGRATED', True):
    urlpatterns = [
        path('register/', AuthDisabledView.as_view(), name='auth-register'),
        path('login/', AuthDisabledView.as_view(), name='auth-login'),
        path('refresh/', AuthDisabledView.as_view(), name='auth-refresh'),
        path('logout/', AuthDisabledView.as_view(), name='auth-logout'),
        path('password-reset/', AuthDisabledView.as_view(), name='auth-password-reset'),
        path('password-reset/confirm/', AuthDisabledView.as_view(), name='auth-password-reset-confirm'),
        path('me/', me, name='auth-me'),
    ]
else:
    urlpatterns = [
        path('register/', RegisterView.as_view(), name='auth-register'),
        path('login/', TokenObtainPairView.as_view(), name='auth-login'),
        path('refresh/', TokenRefreshView.as_view(), name='auth-refresh'),
        path('logout/', TokenBlacklistView.as_view(), name='auth-logout'),
        path('password-reset/', PasswordResetRequestView.as_view(), name='auth-password-reset'),
        path(
            'password-reset/confirm/',
            PasswordResetConfirmView.as_view(),
            name='auth-password-reset-confirm',
        ),
        path('me/', me, name='auth-me'),
    ]
