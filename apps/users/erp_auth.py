"""
ERP JWT authentication — validates User-service tokens (shared SECRET_KEY),
activates the company PostgreSQL schema, and upserts local user mirrors
from SSO claims (users are supplied by the portal, not authored locally).
"""
from __future__ import annotations

import logging
import uuid

from django.contrib.auth import get_user_model
from django.db import transaction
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
    """
    known = {c.value for c in Role}

    slug = (validated_token.get('role_slug') or '').strip().lower().replace('-', '_')
    if slug == 'staff':
        slug = 'employee'
    name = (validated_token.get('role_name') or '').strip().lower()
    if slug in {'admin', 'tenant_admin'} or name in {'admin', 'tenant admin'}:
        return Role.ADMIN
    if slug in {'ceo', 'chief_executive', 'chief_executive_officer'} or name in {
        'ceo', 'chief executive', 'chief executive officer',
    }:
        return Role.CEO
    if slug in {'manager', 'department_head', 'project_manager'} or 'manager' in name or 'head' in name:
        return Role.MANAGER

    raw_id = validated_token.get('role_id')
    if company and raw_id:
        from apps.rbac.services import get_hardcoded_role_for
        mapped = get_hardcoded_role_for(company, raw_id)
        if mapped in known:
            return mapped

    if slug in known:
        return slug

    explicit = validated_token.get('zitrflow_role')
    if explicit in known:
        return explicit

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
    """Absolute profile photo URL from User Service JWT claim."""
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


def _activate_schema_for_token(validated_token):
    """
    Resolve public Client from JWT tenant_id / schema_name, activate schema,
    ensure in-schema Company. Returns (client, company).
    """
    from django.core.cache import cache
    from apps.tenancy.entitlements import (
        fetch_central_product_entitlement,
        refresh_company_modules_from_central,
    )
    from apps.tenants.services import (
        activate_client,
        activate_public,
        ensure_company_in_schema,
        get_client_by_external_id,
        get_client_by_schema,
        provision_tenant,
        schema_name_from_claims,
    )

    tenant_id = validated_token.get('tenant_id')
    if not tenant_id:
        raise AuthenticationFailed('Tenant token required for Zitr Task.')

    activate_public()
    client = get_client_by_external_id(str(tenant_id))
    if not client:
        schema_hint = validated_token.get('schema_name')
        if schema_hint:
            client = get_client_by_schema(str(schema_hint))

    # Fast path: recently validated active client — skip central round-trip
    if client and client.is_active:
        cached = cache.get(f'client-modules:{client.id}')
        if cached is not None:
            activate_client(client)
            company = ensure_company_in_schema(
                client,
                name=validated_token.get('tenant_name') or client.name,
            )
            return client, company

    entitlement = fetch_central_product_entitlement(str(tenant_id))
    if entitlement is not None and entitlement.get('product_enabled') is False:
        if client and client.is_active:
            from apps.tenants.services import sync_client_modules
            sync_client_modules(str(tenant_id), product_enabled=False)
        raise AuthenticationFailed(
            'Zitr Task is not enabled for this organization. '
            'Ask your platform administrator to enable the product.'
        )

    if not client:
        if entitlement is None or not entitlement.get('product_enabled'):
            raise AuthenticationFailed(
                'Zitr Task is not enabled for this organization. '
                'Ask your platform administrator to enable the product.'
            )
        tenant_name = (
            validated_token.get('tenant_name')
            or validated_token.get('schema_name')
            or 'Company'
        )
        raw_modules = entitlement.get('enabled_modules') if entitlement else None
        try:
            client, company, _ = provision_tenant(
                external_tenant_id=str(tenant_id),
                name=tenant_name,
                schema_name=schema_name_from_claims(
                    schema_name=validated_token.get('schema_name'),
                    tenant_name=tenant_name,
                    tenant_id=str(tenant_id),
                ),
                enabled_modules=raw_modules,
            )
        except Exception as exc:
            logger.exception('Lazy schema provision failed for tenant %s', tenant_id)
            raise AuthenticationFailed(f'Unable to provision company schema: {exc}') from exc
        activate_client(client)
        try:
            refresh_company_modules_from_central(company, force=True, payload=entitlement)
        except Exception:
            logger.exception('Module entitlement refresh failed for company %s', company.id)
        cache.set(f'client-modules:{client.id}', list(client.enabled_modules or []), 60)
        return client, company

    if not client.is_active and (
        entitlement is None or not entitlement.get('product_enabled')
    ):
        raise AuthenticationFailed(
            'Zitr Task is not enabled for this organization. '
            'Ask your platform administrator to enable the product.'
        )

    # Reactivate if portal re-enabled product
    if not client.is_active and entitlement and entitlement.get('product_enabled'):
        client.is_active = True
        client.save(update_fields=['is_active', 'updated_at'])

    tenant_name = validated_token.get('tenant_name') or client.name
    if tenant_name and client.name != tenant_name:
        client.name = tenant_name
        client.save(update_fields=['name', 'updated_at'])

    activate_client(client)
    company = ensure_company_in_schema(client, name=tenant_name)

    try:
        refresh_company_modules_from_central(
            company,
            force=False,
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

    cache.set(f'client-modules:{client.id}', list(client.enabled_modules or []), 60)
    return client, company


def ensure_company_for_tenant(validated_token) -> Company:
    """Backward-compatible helper: activate schema + return in-schema Company."""
    _client, company = _activate_schema_for_token(validated_token)
    return company


def ensure_local_user(validated_token) -> User:
    """
    Activate company schema from JWT, then upsert user mirror from SSO claims.
    User details are always supplied by the portal token / sync payload.
    """
    user_id = validated_token.get('user_id')
    email = (validated_token.get('email') or '').lower().strip()
    if not user_id or not email:
        raise AuthenticationFailed('Invalid ERP token claims.')

    try:
        user_uuid = uuid.UUID(str(user_id))
    except (TypeError, ValueError) as exc:
        raise AuthenticationFailed('Invalid user_id in token.') from exc

    # Schema create/migrate must not run inside atomic
    _client, company = _activate_schema_for_token(validated_token)

    with transaction.atomic():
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
            if central_role_id and user.central_role_id != central_role_id:
                user.central_role_id = central_role_id
                updated_fields.append('central_role_id')
            if role_slug and user.role_slug != role_slug:
                user.role_slug = role_slug
                updated_fields.append('role_slug')
            if role_name and user.role_name != role_name:
                user.role_name = role_name
                updated_fields.append('role_name')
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
    Activates the company schema, then clones/links the SSO user into that schema.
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
