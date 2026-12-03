"""
Sync per-user org-unit membership from User service for assignee filtering.
"""
from __future__ import annotations

import logging

from django.core.cache import cache
from django.db.models import Q

from apps.tenancy.http_unix import http_json

logger = logging.getLogger(__name__)

USER_ACCESS_CACHE_TTL = 30


def _central_auth_base() -> str:
    from django.conf import settings
    return (
        getattr(settings, 'CENTRAL_AUTH_INTERNAL_URL', None)
        or getattr(settings, 'CENTRAL_AUTH_URL', None)
        or ''
    ).rstrip('/')


def _internal_key() -> str:
    from django.conf import settings
    return getattr(settings, 'ERP_INTERNAL_KEY', None) or settings.SECRET_KEY


def fetch_central_user_access(company) -> dict | None:
    tenant_id = getattr(company, 'external_tenant_id', None)
    base = _central_auth_base()
    if not base or not tenant_id:
        return None
    return http_json(
        base,
        'GET',
        f'/api/v1/internal/companies/{tenant_id}/user-access/',
        headers={'X-ERP-Internal-Key': _internal_key()},
        timeout=5,
    )


def refresh_company_user_access_from_central(company, *, force: bool = False) -> bool:
    """
    Upsert local User.org_access_scope / org_unit_external_ids from User service.
    Returns True when a successful sync ran.
    """
    if company is None:
        return False

    cache_key = f'zitr_user_access_pull:{company.id}'
    if not force and cache.get(cache_key) is not None:
        return bool(cache.get(cache_key))

    data = fetch_central_user_access(company)
    if data is None:
        cache.set(cache_key, False, timeout=USER_ACCESS_CACHE_TTL)
        return False

    rows = data.get('users') or []
    multiple = bool(data.get('multiple_branches_enabled', True))
    by_id = {}
    by_email = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        uid = str(row.get('user_id') or '')
        email = (row.get('email') or '').lower().strip()
        payload = {
            'user_id': uid,
            'email': email,
            'full_name': row.get('full_name') or email.split('@')[0],
            'is_active': bool(row.get('is_active', True)),
            'role_id': row.get('role_id'),
            'role_slug': row.get('role_slug'),
            'role_name': row.get('role_name'),
            'org_access_scope': 'all' if row.get('access_scope') == 'all' else 'branch',
            'org_unit_external_ids': [
                str(x) for x in (row.get('unit_external_ids') or []) if x
            ],
            'access_scope': row.get('access_scope'),
            'unit_external_ids': row.get('unit_external_ids') or [],
            'multiple_branches_enabled': multiple,
        }
        if uid:
            by_id[uid] = payload
        if email:
            by_email[email] = payload

    from apps.users.central_provision import upsert_user_from_central

    created = 0
    updated = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        uid = str(row.get('user_id') or '')
        email = (row.get('email') or '').lower().strip()
        provision_row = by_id.get(uid) or by_email.get(email)
        if not provision_row:
            continue
        user_obj, was_created = upsert_user_from_central(company, provision_row)
        if not user_obj:
            continue
        if was_created:
            created += 1
        else:
            updated += 1

    cache.set(cache_key, True, timeout=USER_ACCESS_CACHE_TTL)
    logger.info(
        'Company %s user-access sync: rows=%s created=%s updated=%s',
        company.id, len(rows), created, updated,
    )
    return True


def users_for_active_branch(qs, request):
    """
    Restrict a User queryset to people who may work in the active hierarchy unit.
    No-op when branch filtering is off.

    Company admins / CEOs see the full company roster (create → list parity).
    Assignee pickers that need unit isolation should pass a non-admin context
    or filter client-side; org admins must see users they just created.
    """
    ensure = getattr(request, 'ensure_branch_context', None)
    if callable(ensure):
        ensure()
    if not getattr(request, 'branch_filtering_enabled', False):
        return qs

    viewer = getattr(request, 'user', None)
    if viewer is not None and getattr(viewer, 'is_authenticated', False):
        role = (getattr(viewer, 'role', None) or '').strip().lower()
        if role in ('admin', 'ceo') or getattr(viewer, 'is_admin', False):
            return qs

    active_id = getattr(request, 'active_branch_id', None)
    if not active_id:
        return qs.none()

    from apps.tenancy.models import Branch
    branch = Branch.objects.filter(id=active_id).first()
    if not branch or not branch.external_id:
        return qs.none()

    ext = str(branch.external_id)
    return qs.filter(
        Q(org_access_scope='all') | Q(org_unit_external_ids__contains=[ext])
    )


def stamp_user_org_access_from_request(user, request) -> None:
    """
    Ensure a newly created local user is visible under the active org unit.
    Prefer company-wide ('all') when the creator has all-scope; otherwise
    stamp the active unit so list-after-create works on multi-branch servers.
    """
    ensure = getattr(request, 'ensure_branch_context', None)
    if callable(ensure):
        ensure()
    if not getattr(request, 'branch_filtering_enabled', False):
        if not user.org_access_scope:
            user.org_access_scope = 'all'
            user.save(update_fields=['org_access_scope', 'updated_at'])
        return

    creator = getattr(request, 'user', None)
    creator_scope = getattr(creator, 'org_access_scope', 'all') or 'all'
    if creator_scope == 'all':
        if user.org_access_scope != 'all' or user.org_unit_external_ids:
            user.org_access_scope = 'all'
            user.org_unit_external_ids = []
            user.save(update_fields=['org_access_scope', 'org_unit_external_ids', 'updated_at'])
        return

    from apps.tenancy.branch_scope import default_branch_for_create
    branch = default_branch_for_create(request)
    if not branch or not branch.external_id:
        user.org_access_scope = 'all'
        user.org_unit_external_ids = []
        user.save(update_fields=['org_access_scope', 'org_unit_external_ids', 'updated_at'])
        return

    ext = str(branch.external_id)
    ids = list(user.org_unit_external_ids or [])
    if ext not in ids:
        ids.append(ext)
    user.org_access_scope = 'branch'
    user.org_unit_external_ids = ids
    user.save(update_fields=['org_access_scope', 'org_unit_external_ids', 'updated_at'])


def assert_user_allowed_for_active_branch(user_obj, request, field_label='User'):
    """Raise ValidationError if user_obj is outside the active unit."""
    from rest_framework.exceptions import ValidationError

    ensure = getattr(request, 'ensure_branch_context', None)
    if callable(ensure):
        ensure()
    if not getattr(request, 'branch_filtering_enabled', False):
        return
    if user_obj is None:
        return
    allowed = users_for_active_branch(
        type(user_obj).objects.filter(pk=user_obj.pk),
        request,
    ).exists()
    if not allowed:
        raise ValidationError({
            field_label: f'{field_label} is not assigned to the selected organisation unit.',
        })
