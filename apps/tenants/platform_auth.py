"""
JWT auth for PlatformAdmin (public schema) — independent of tenant users.User.
"""
from __future__ import annotations

from django.utils import timezone
from rest_framework import authentication, exceptions
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from apps.tenants.models import PlatformAdmin
from apps.tenants.services import activate_public


PLATFORM_CLAIM = 'platform_admin_id'


class PlatformAccessToken(AccessToken):
    token_type = 'platform_access'


class PlatformRefreshToken(RefreshToken):
    token_type = 'platform_refresh'
    access_token_class = PlatformAccessToken


def issue_platform_tokens(admin: PlatformAdmin) -> dict:
    refresh = PlatformRefreshToken()
    refresh[PLATFORM_CLAIM] = str(admin.id)
    refresh['email'] = admin.email
    access = refresh.access_token
    access[PLATFORM_CLAIM] = str(admin.id)
    access['email'] = admin.email
    return {
        'access': str(access),
        'refresh': str(refresh),
        'token_type': 'Bearer',
    }


class PlatformJWTAuthentication(authentication.BaseAuthentication):
    """Authenticate PlatformAdmin from Bearer JWT with platform_admin_id claim."""

    keyword = 'Bearer'

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).decode('utf-8')
        if not header:
            return None
        parts = header.split()
        if len(parts) != 2 or parts[0] != self.keyword:
            return None
        raw = parts[1]
        try:
            token = PlatformAccessToken(raw)
        except (InvalidToken, TokenError):
            # Fall back: accept standard access tokens that carry our claim
            # (covers older sessions / type-claim mismatches after reloads).
            try:
                token = AccessToken(raw)
            except (InvalidToken, TokenError) as exc:
                raise exceptions.AuthenticationFailed('Invalid platform token.') from exc

        admin_id = token.get(PLATFORM_CLAIM)
        if not admin_id:
            # Not a platform token — let other authenticators handle company JWTs
            return None

        activate_public()
        admin = PlatformAdmin.objects.filter(id=admin_id, is_active=True).first()
        if not admin:
            raise exceptions.AuthenticationFailed('Platform admin not found or inactive.')
        request.platform_admin = admin
        return (admin, token)


class IsPlatformAdmin:
    """DRF permission: request.user is an active PlatformAdmin."""

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        return isinstance(user, PlatformAdmin) and user.is_active

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)


def authenticate_platform_admin(email: str, password: str) -> PlatformAdmin:
    activate_public()
    admin = PlatformAdmin.objects.filter(email=(email or '').strip().lower()).first()
    if not admin or not admin.is_active or not admin.check_password(password):
        raise ValueError('Invalid email or password.')
    admin.last_login = timezone.now()
    admin.save(update_fields=['last_login', 'updated_at'])
    return admin
