"""
ERP JWT authentication — validates User-service tokens (shared SECRET_KEY)
and clones/links local Zitr Task users + companies on first access.

Expected claims: user_id, email, tenant_id, role_id, role_slug
(see docs/JWT_CONTRACT.md).
"""
from __future__ import annotations

import logging
import uuid

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.text import slugify
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, AuthenticationFailed

from apps.tenancy.models import Company
from apps.users.models import Role

User = get_user_model()
logger = logging.getLogger(__name__)


def map_erp_role_to_zitrflow(validated_token, company=None) -> str:
    """
    Legacy local User.role CharField (admin/manager/coordinator/employee/reviewer).
    Prefer company CentralRoleMapping for the JWT role_id, then JWT role_slug.
    Tenant Admin / Admin names always resolve to admin.
    """
    known = {c.value for c in Role}

    slug = (validated_token.get('role_slug') or '').strip().lower().replace('-', '_')
    # Map common central role slugs onto Zitrflow hardcoded types
    if slug == 'staff':
        slug = 'employee'
    name = (validated_token.get('role_name') or '').strip().lower()
    # Always treat Tenant Admin / Admin identity as admin (even before mapping table)
    if slug in {'admin', 'tenant_admin'} or name in {'admin', 'tenant admin'}:
        return Role.ADMIN
    if slug in {'ceo', 'chief_executive', 'chief_executive_officer'} or name in {'ceo', 'chief executive', 'chief executive officer'}:
        return Role.CEO
    if slug in {'manager', 'department_head', 'project_manager'} or 'manager' in name or 'head' in name:
        return Role.MANAGER

    # 1) Admin-configured mapping in Zitrflow
    raw_id = validated_token.get('role_id')
    if company and raw_id:
        from apps.rbac.services import get_hardcoded_role_for
        mapped = get_hardcoded_role_for(company, raw_id)
        if mapped in known:
            return mapped

    # 2) JWT slug when it already matches a hardcoded type
    if slug in known:
        return slug

    explicit = validated_token.get('zitrflow_role')
    if explicit in known:
        return explicit

    # Unknown custom role with no mapping yet â†’ employee fallback for legacy UI
    return Role.EMPLOYEE


def full_name_from_token(validated_token) -> str:
    name = (validated_token.get('name') or '').strip()
    if name:
        return name
    first = (validated_token.get('first_name') or '').strip()
    last = (validated_token.get('last_name') or '').strip()
    combined = f'{first} {last}'.strip()
    if combined:
        return combined
    email = validated_token.get('email') or ''
    return email.split('@')[0] or 'User'


def resolve_profile_photo_url(validated_token) -> str:
    """Absolute profile photo URL from User Service JWT claim.

    Never persist loopback hosts — browsers on hosted Sprint cannot load them.
    """
    raw = (
        validated_token.get('profile_photo_url')
        or validated_token.get('profile_photo')
        or ''
    )
    raw = str(raw).strip()
    if not raw:
        return ''
    from django.conf import settings
    from urllib.parse import urlparse

    base = (getattr(settings, 'CENTRAL_AUTH_URL', None) or '').rstrip('/')
    if raw.startswith('http://') or raw.startswith('https://'):
        try:
            parsed = urlparse(raw)
            host = (parsed.hostname or '').lower()
        except Exception:
            return raw
        if host in ('127.0.0.1', 'localhost') and base:
            path = parsed.path or ''
            query = parsed.query
            suffix = f'?{query}' if query else ''
            path = path if path.startswith('/') else f'/{path}'
            return f'{base}{path}{suffix}'
        return raw
    if not base:
        return raw
    path = raw if raw.startswith('/') else f'/{raw}'
    return f'{base}{path}'


def _parse_role_id(validated_token):
    raw = validated_token.get('role_id')
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


@transaction.atomic
def ensure_company_for_tenant(validated_token) -> Company:
    tenant_id = validated_token.get('tenant_id')
    if not tenant_id:
        raise AuthenticationFailed('Tenant token required for Zitr Task.')

    from django.core.cache import cache
    from apps.tenancy.entitlements import (
        fetch_central_product_entitlement,
        modules_cache_key,
        refresh_company_modules_from_central,
    )

    company = Company.objects.filter(external_tenant_id=str(tenant_id)).first()

    # Fast path: recently validated active company — skip central round-trip
    if company and company.is_active:
        cached = cache.get(modules_cache_key(company.id))
        if cached is not None:
            tenant_name = validated_token.get('tenant_name') or company.name
            if tenant_name and company.name != tenant_name:
                company.name = tenant_name
                company.save(update_fields=['name', 'updated_at'])
            return company

    entitlement = fetch_central_product_entitlement(str(tenant_id))
    if entitlement is not None and entitlement.get('product_enabled') is False:
        if company and company.is_active:
            company.is_active = False
            company.enabled_modules = []
            company.save(update_fields=['is_active', 'enabled_modules', 'updated_at'])
        raise AuthenticationFailed(
            'Zitr Task is not enabled for this organization. '
            'Ask your platform administrator to enable the product.'
        )

    created = False
    if company:
        if not company.is_active and (
            entitlement is None or not entitlement.get('product_enabled')
        ):
            raise AuthenticationFailed(
                'Zitr Task is not enabled for this organization. '
                'Ask your platform administrator to enable the product.'
            )
        tenant_name = validated_token.get('tenant_name') or company.name
        if tenant_name and company.name != tenant_name:
            company.name = tenant_name
            company.save(update_fields=['name', 'updated_at'])
    else:
        # Only create a company when Platform Admin has enabled the product.
        if entitlement is None or not entitlement.get('product_enabled'):
            raise AuthenticationFailed(
                'Zitr Task is not enabled for this organization. '
                'Ask your platform administrator to enable the product.'
            )
        tenant_name = validated_token.get('tenant_name') or validated_token.get('schema_name') or 'Company'
        base_slug = slugify(tenant_name) or f'tenant-{str(tenant_id)[:8]}'
        slug = base_slug
        idx = 1
        while Company.objects.filter(slug=slug).exists():
            slug = f'{base_slug}-{idx}'
            idx += 1

        from apps.tenancy.module_catalog import CORE_FEATURES
        raw_modules = entitlement.get('enabled_modules')
        modules = list(raw_modules) if isinstance(raw_modules, list) and raw_modules else list(CORE_FEATURES)
        company = Company.objects.create(
            name=tenant_name,
            slug=slug,
            external_tenant_id=str(tenant_id),
            is_active=True,
            enabled_modules=modules,
        )
        created = True

    if created:
        from apps.rbac.services import seed_company_rbac
        seed_company_rbac(company)

    try:
        # Reuse the entitlement we already fetched — avoid a second HTTP call
        refresh_company_modules_from_central(
            company,
            force=created,
            payload=entitlement,
        )
        if not company.is_active:
            raise AuthenticationFailed(
                'Zitr Task is not enabled for this organization. '
                'Ask your platform administrator to enable the product.'
            )
    except AuthenticationFailed:
        raise
    except Exception:
        logger.exception('Module entitlement refresh failed for company %s', company.id)

    return company


@transaction.atomic
def ensure_local_user(validated_token) -> User:
    user_id = validated_token.get('user_id')
    email = (validated_token.get('email') or '').lower().strip()
    if not user_id or not email:
        raise AuthenticationFailed('Invalid ERP token claims.')

    try:
        user_uuid = uuid.UUID(str(user_id))
    except (TypeError, ValueError) as exc:
        raise AuthenticationFailed('Invalid user_id in token.') from exc

    # Allow platform admins to access Zitr Task for administration purposes
    # if validated_token.get('is_platform_admin'):
    #     raise AuthenticationFailed('Platform admin tokens cannot access Zitr Task.')
    company = ensure_company_for_tenant(validated_token)
    role = map_erp_role_to_zitrflow(validated_token, company=company)
    name = full_name_from_token(validated_token)
    central_role_id = _parse_role_id(validated_token)
    role_slug = (validated_token.get('role_slug') or role or '').strip().lower()
    role_name = (validated_token.get('role_name') or role_slug or '').strip()
    avatar_url = resolve_profile_photo_url(validated_token)

    user = User.objects.filter(id=user_uuid).first()
    if not user:
        user = User.objects.filter(email__iexact=email).first()

    if user:
        updated_fields = []
        if user.email.lower() != email:
            user.email = email
            updated_fields.append('email')
        if user.full_name != name:
            user.full_name = name
            updated_fields.append('full_name')
        if user.company_id != company.id:
            user.company = company
            updated_fields.append('company')
        # Sync central role identity on every request (central owns roles)
        if central_role_id and user.central_role_id != central_role_id:
            user.central_role_id = central_role_id
            updated_fields.append('central_role_id')
        if role_slug and user.role_slug != role_slug:
            user.role_slug = role_slug
            updated_fields.append('role_slug')
        if role_name and user.role_name != role_name:
            user.role_name = role_name
            updated_fields.append('role_name')
        # Always re-sync legacy User.role from JWT-derived mapping
        if user.role != role:
            user.role = role
            updated_fields.append('role')
        if avatar_url != (user.avatar_url or ''):
            user.avatar_url = avatar_url
            updated_fields.append('avatar_url')
        want_staff = role == Role.ADMIN
        if user.is_staff != want_staff:
            user.is_staff = want_staff
            updated_fields.append('is_staff')
        # Mirror active status from central JWT (issued only for active users).
        # Reactivate only when claim explicitly says True (edit-form sync is primary path).
        central_active = validated_token.get('is_active')
        if central_active is False:
            if user.is_active:
                user.is_active = False
                updated_fields.append('is_active')
                updated_fields.append('updated_at')
                user.save(update_fields=list(dict.fromkeys(updated_fields)))
            raise AuthenticationFailed('User account is inactive.')
        if not user.is_active:
            if central_active is True:
                user.is_active = True
                updated_fields.append('is_active')
            else:
                raise AuthenticationFailed('User account is inactive.')
        if updated_fields:
            updated_fields.append('updated_at')
            user.save(update_fields=list(dict.fromkeys(updated_fields)))
        _sync_user_org_access_from_token(user, validated_token)
        return user

    from apps.rbac.models import synthetic_role_id
    if central_role_id is None:
        central_role_id = synthetic_role_id(company.id, role)

    user = User(
        id=user_uuid,
        email=email,
        full_name=name,
        company=company,
        role=role,
        central_role_id=central_role_id,
        role_slug=role_slug or role,
        role_name=role_name or role,
        avatar_url=avatar_url,
        is_active=True,
        is_staff=role == Role.ADMIN,
    )
    user.set_unusable_password()
    user.save()
    _sync_user_org_access_from_token(user, validated_token)

    if company.owner_id is None and role == Role.ADMIN:
        company.owner = user
        company.save(update_fields=['owner', 'updated_at'])

    return user


def _sync_user_org_access_from_token(user, validated_token):
    """Keep the authenticated user's org-unit membership fresh from JWT."""
    multi = validated_token.get('multiple_branches_enabled')
    if multi is False or str(multi).lower() in ('0', 'false'):
        if user.org_access_scope != 'all' or user.org_unit_external_ids:
            user.org_access_scope = 'all'
            user.org_unit_external_ids = []
            user.save(update_fields=['org_access_scope', 'org_unit_external_ids', 'updated_at'])
        return

    access_scope = (str(validated_token.get('access_scope') or '')).strip().lower()
    if access_scope == 'all' or not multi:
        scope = 'all'
        ids = []
    else:
        scope = 'branch'
        ids = [str(x) for x in (validated_token.get('branch_ids') or []) if x]
        if not ids:
            raw_units = validated_token.get('org_units') or []
            if isinstance(raw_units, (list, tuple)):
                ids = [
                    str(u.get('external_id'))
                    for u in raw_units
                    if isinstance(u, dict) and u.get('external_id')
                ]

    if user.org_access_scope != scope or list(user.org_unit_external_ids or []) != ids:
        user.org_access_scope = scope
        user.org_unit_external_ids = ids
        user.save(update_fields=['org_access_scope', 'org_unit_external_ids', 'updated_at'])


class ERPJWTAuthentication(JWTAuthentication):
    """
    Accepts JWTs signed with the shared User-service SECRET_KEY.
    On first request, clones the ERP user into Zitr Task with the same UUID.
    """

    def get_validated_token(self, raw_token):
        token = super().get_validated_token(raw_token)
        from apps.users.central_session import central_access_revoked
        if central_access_revoked(raw_token):
            raise InvalidToken('Session has been revoked.')
        return token

    def get_user(self, validated_token):
        try:
            user = ensure_local_user(validated_token)
        except AuthenticationFailed:
            raise
        except Exception as exc:
            raise InvalidToken(f'Unable to resolve ERP user: {exc}') from exc

        if not user.is_active:
            raise AuthenticationFailed('User is inactive.')
        return user
