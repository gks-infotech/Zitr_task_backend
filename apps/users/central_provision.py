"""
Provision / update local users pushed from the central User service.
Used by internal ERP sync and by pull-based user-access refresh.
"""
from __future__ import annotations

import logging
import uuid

from django.db import transaction

from apps.tenancy.models import Company
from apps.users.erp_auth import map_erp_role_to_zitrflow
from apps.users.models import Role, User

logger = logging.getLogger(__name__)


def _role_claims_from_row(row: dict) -> dict:
    return {
        'role_id': row.get('role_id'),
        'role_slug': row.get('role_slug') or '',
        'role_name': row.get('role_name') or '',
    }


def _apply_org_access(user: User, row: dict, *, multiple_branches_enabled: bool) -> None:
    if not multiple_branches_enabled:
        if user.org_access_scope != 'all' or user.org_unit_external_ids:
            user.org_access_scope = 'all'
            user.org_unit_external_ids = []
            user.save(update_fields=['org_access_scope', 'org_unit_external_ids', 'updated_at'])
        return

    access_scope = (str(row.get('access_scope') or '')).strip().lower()
    if access_scope == 'all':
        scope = 'all'
        ids: list[str] = []
    else:
        ids = [str(x) for x in (row.get('unit_external_ids') or []) if x]
        # Branch scope with no units makes the user invisible on every list —
        # treat as company-wide until central sends real unit ids.
        if not ids:
            scope = 'all'
        else:
            scope = 'branch'

    changed = False
    if user.org_access_scope != scope:
        user.org_access_scope = scope
        changed = True
    if list(user.org_unit_external_ids or []) != ids:
        user.org_unit_external_ids = ids
        changed = True
    if changed:
        user.save(update_fields=['org_access_scope', 'org_unit_external_ids', 'updated_at'])


@transaction.atomic
def upsert_user_from_central(company: Company, row: dict) -> tuple[User | None, bool]:
    """
    Create or update a Zitr Task user from a central User service row.
    Returns (user, created).
    """
    raw_id = row.get('user_id')
    email = (row.get('email') or '').strip().lower()
    if not raw_id or not email:
        return None, False

    try:
        user_uuid = uuid.UUID(str(raw_id))
    except (TypeError, ValueError):
        return None, False

    full_name = (row.get('full_name') or email.split('@')[0] or 'User').strip()
    is_active = bool(row.get('is_active', True))
    role_claims = _role_claims_from_row(row)
    role = map_erp_role_to_zitrflow(role_claims, company=company)
    role_slug = (role_claims.get('role_slug') or role or '').strip().lower()
    role_name = (role_claims.get('role_name') or role_slug or role or '').strip()
    avatar_url = str(row.get('profile_photo_url') or row.get('avatar_url') or '').strip()
    from django.conf import settings
    from urllib.parse import urlparse
    base = (getattr(settings, 'CENTRAL_AUTH_URL', None) or '').rstrip('/')
    if avatar_url.startswith('http://') or avatar_url.startswith('https://'):
        try:
            parsed = urlparse(avatar_url)
            host = (parsed.hostname or '').lower()
        except Exception:
            host = ''
        if host in ('127.0.0.1', 'localhost') and base:
            path = parsed.path or ''
            query = parsed.query
            suffix = f'?{query}' if query else ''
            path = path if path.startswith('/') else f'/{path}'
            avatar_url = f'{base}{path}{suffix}'
    elif avatar_url and base:
        path = avatar_url if avatar_url.startswith('/') else f'/{avatar_url}'
        avatar_url = f'{base}{path}'
    phone = str(row.get('phone') or '').strip()
    central_role_id = None
    raw_role_id = role_claims.get('role_id')
    if raw_role_id:
        try:
            central_role_id = uuid.UUID(str(raw_role_id))
        except (TypeError, ValueError):
            central_role_id = None

    user = User.objects.filter(id=user_uuid).first()
    if not user:
        user = User.objects.filter(email__iexact=email).first()

    multiple = bool(row.get('multiple_branches_enabled', True))

    if user:
        updated_fields = []
        if user.email.lower() != email:
            user.email = email
            updated_fields.append('email')
        if user.full_name != full_name:
            user.full_name = full_name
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
        if phone and getattr(user, 'phone', '') != phone:
            user.phone = phone
            updated_fields.append('phone')
        want_staff = role == Role.ADMIN
        if user.is_staff != want_staff:
            user.is_staff = want_staff
            updated_fields.append('is_staff')
        if user.is_active != is_active:
            user.is_active = is_active
            updated_fields.append('is_active')
        if updated_fields:
            updated_fields.append('updated_at')
            user.save(update_fields=list(dict.fromkeys(updated_fields)))
        _apply_org_access(user, row, multiple_branches_enabled=multiple)
        return user, False

    from apps.rbac.models import synthetic_role_id
    if central_role_id is None:
        central_role_id = synthetic_role_id(company.id, role)

    user = User(
        id=user_uuid,
        email=email,
        full_name=full_name,
        company=company,
        role=role,
        central_role_id=central_role_id,
        role_slug=role_slug or role,
        role_name=role_name or role,
        avatar_url=avatar_url,
        phone=phone,
        is_active=is_active,
        is_staff=role == Role.ADMIN,
    )
    user.set_unusable_password()
    user.save()
    _apply_org_access(user, row, multiple_branches_enabled=multiple)

    if company.owner_id is None and role == Role.ADMIN:
        company.owner = user
        company.save(update_fields=['owner', 'updated_at'])

    logger.info('Provisioned Zitr Task user %s for company %s', user.id, company.id)
    return user, True
