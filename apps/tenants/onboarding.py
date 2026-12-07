"""
Invite link → customer self-service tenant create → company schema provisioning.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.text import slugify

from apps.tenants.models import RESERVED_SUBDOMAINS, Client, OnboardingToken, PlatformAdmin
from apps.tenants.services import (
    activate_public,
    ensure_domain_for_client,
    provision_tenant,
    sanitize_schema_name,
    tenant_context,
)

logger = logging.getLogger(__name__)

_SUBDOMAIN_RE = re.compile(r'^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$')
_SCHEMA_RE = re.compile(r'^[a-z][a-z0-9_]{2,62}$')


def normalize_subdomain(raw: str) -> str:
    value = slugify((raw or '').strip().lower()).replace('_', '-')
    value = value.strip('-')
    return value[:63]


def validate_subdomain(subdomain: str) -> str:
    sub = normalize_subdomain(subdomain)
    if not sub or not _SUBDOMAIN_RE.match(sub):
        raise ValueError('Subdomain must be 1–63 chars: lowercase letters, numbers, hyphens.')
    if sub in RESERVED_SUBDOMAINS:
        raise ValueError(f'Subdomain "{sub}" is reserved.')
    if Client.objects.filter(subdomain=sub).exists():
        raise ValueError(f'Subdomain "{sub}" is already taken.')
    if Domain_exists_for_host(sub):
        raise ValueError(f'Subdomain "{sub}" host is already mapped.')
    return sub


def Domain_exists_for_host(sub: str) -> bool:
    from apps.tenants.models import Domain

    apex = getattr(settings, 'PUBLIC_TENANT_DOMAIN', 'localhost')
    host = f'{sub}.{apex}'.lower()
    return Domain.objects.filter(domain=host).exists()


def validate_schema_name(raw: str) -> str:
    schema = sanitize_schema_name((raw or '').strip().lower())
    if not schema or not _SCHEMA_RE.match(schema):
        raise ValueError('Schema name: min 3 chars, lowercase letters, numbers, underscores.')
    if schema in RESERVED_SUBDOMAINS or schema == 'public':
        raise ValueError(f'Schema "{schema}" is reserved.')
    if Client.objects.filter(schema_name=schema).exists():
        raise ValueError(f'Schema "{schema}" is already taken.')
    return schema


def create_onboarding_token(
    *,
    email: str = '',
    customer_name: str = '',
    payment_reference: str = '',
    plan_code: str = '',
    enabled_modules=None,
    expires_in_days: int | None = None,
    created_by: PlatformAdmin | None = None,
    metadata: dict | None = None,
) -> OnboardingToken:
    activate_public()
    days = expires_in_days
    if days is None:
        days = int(getattr(settings, 'ONBOARDING_TOKEN_EXPIRY_DAYS', 14))
    email_clean = (email or '').strip().lower()
    if not email_clean:
        # Open share link — customer enters their own admin email on the form
        email_clean = f'invite@{normalize_subdomain(customer_name) or "customer"}.pending'
        if '@' not in email_clean or len(email_clean) > 254:
            email_clean = 'invite@customer.pending'
    token = OnboardingToken(
        email=email_clean,
        customer_name=(customer_name or '').strip(),
        payment_reference=(payment_reference or '').strip(),
        plan_code=(plan_code or '').strip(),
        enabled_modules=list(enabled_modules or []),
        expires_at=timezone.now() + timedelta(days=max(1, int(days or 14))),
        created_by=created_by,
        metadata=dict(metadata or {}),
        status=OnboardingToken.Status.PENDING,
    )
    token.save()
    return token


def get_usable_onboarding_token(raw_token: str) -> OnboardingToken:
    activate_public()
    invite = OnboardingToken.objects.filter(token=(raw_token or '').strip()).first()
    if not invite:
        raise ValueError('Invalid onboarding link.')
    invite.mark_expired_if_needed()
    if not invite.is_usable:
        raise ValueError(f'Onboarding link is {invite.status}.')
    return invite


def onboarding_link_for_token(token: OnboardingToken, *, frontend_base: str | None = None) -> str:
    """
    Build a public onboard URL. Prefer an explicit frontend base (from the
    Platform Admin browser Origin) so local ports like :3012 stay correct.
    """
    base = (frontend_base or '').strip().rstrip('/')
    if not base:
        base = (
            getattr(settings, 'PUBLIC_APP_URL', None)
            or getattr(settings, 'FRONTEND_URL', None)
            or 'http://localhost:3012'
        )
    return f'{str(base).rstrip("/")}/onboard?token={token.token}'


def build_tenant_login_url(*, host: str, schema_name: str) -> str:
    """Frontend login URL for a tenant host (local keeps FRONTEND/PUBLIC_APP port)."""
    from urllib.parse import quote, urlparse

    base = (
        getattr(settings, 'PUBLIC_APP_URL', None)
        or getattr(settings, 'FRONTEND_URL', None)
        or 'http://localhost:3012'
    )
    parsed = urlparse(str(base).rstrip('/'))
    scheme = parsed.scheme or 'http'
    port = parsed.port
    host_only = (host or '').strip().lower().split(':')[0]
    if not host_only:
        host_only = 'localhost'
    is_local = (
        host_only == 'localhost'
        or host_only == '127.0.0.1'
        or host_only.endswith('.localhost')
    )
    if is_local and port:
        netloc = f'{host_only}:{port}'
    else:
        netloc = host_only
    org = quote((schema_name or '').strip().lower())
    suffix = f'?org={org}' if org else ''
    return f'{scheme}://{netloc}/login{suffix}'


def _pos_int(data: dict, key: str, default: int) -> int:
    raw = data.get(key)
    if raw in (None, ''):
        return default
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return default


@transaction.atomic
def provision_self_service_tenant(
    *,
    organization_name: str,
    subdomain: str = '',
    admin_email: str | None = None,
    admin_password: str | None = None,
    admin_name: str = '',
    schema_name: str = '',
    domain: str = '',
    profile: dict | None = None,
    external_id: str = '',
    enabled_modules=None,
) -> tuple[Client, dict]:
    """
    Public self-registration: create public Client + Domain, migrate company schema,
    seed company admin. Schema/subdomain derived from company name when omitted.
    """
    activate_public()
    profile = dict(profile or {})
    org = (organization_name or profile.get('name') or '').strip()
    if not org:
        raise ValueError('Company name is required.')

    apex = getattr(settings, 'PUBLIC_TENANT_DOMAIN', 'localhost')
    domain_raw = (domain or profile.get('domain') or subdomain or '').strip().lower()
    if not domain_raw:
        # Derive subdomain from company name
        domain_raw = normalize_subdomain(org) or slugify(org).replace('_', '-')[:30]
    if not domain_raw:
        raise ValueError('Domain / subdomain is required.')
    if '.' in domain_raw:
        sub = domain_raw.split('.')[0]
        host = domain_raw.split(':')[0]
    else:
        sub = validate_subdomain(domain_raw)
        host = f'{sub}.{apex}'

    sub = validate_subdomain(sub)

    raw_schema = (schema_name or profile.get('schema_name') or '').strip()
    if not raw_schema:
        raw_schema = sanitize_schema_name(org) or sub.replace('-', '_')
    schema = validate_schema_name(raw_schema)

    email = (admin_email or profile.get('admin_email') or '').strip().lower()
    if not email or email.endswith('@customer.pending') or email.endswith('.pending'):
        email = (profile.get('admin_email') or admin_email or '').strip().lower()
    if not email:
        raise ValueError('Admin login email is required.')
    if not admin_password and not profile.get('admin_password'):
        raise ValueError('Admin login password is required.')
    password = admin_password or profile.get('admin_password')

    ext = (external_id or profile.get('external_tenant_id') or f'self-{schema}-{timezone.now().timestamp():.0f}')[:64]
    client, company, _created = provision_tenant(
        external_tenant_id=ext,
        name=org,
        schema_name=schema,
        enabled_modules=enabled_modules or profile.get('enabled_modules') or None,
        domain_name=apex,
        run_migrations=True,
    )

    client.subdomain = sub
    client.legal_name = (profile.get('legal_name') or '')[:255]
    client.industry_type = (profile.get('industry_type') or '')[:100]
    client.address = profile.get('address') or ''
    client.country = (profile.get('country') or 'India')[:100]
    client.timezone = (profile.get('timezone') or 'Asia/Kolkata')[:64]
    client.primary_contact = (profile.get('primary_contact') or admin_name or '')[:255]
    client.contact_email = (profile.get('contact_email') or email)[:254]
    client.contact_phone = (profile.get('contact_phone') or '')[:40]
    client.admin_email = email[:254]
    client.seat_limit = _pos_int(profile, 'max_users', _pos_int(profile, 'seat_limit', 10))
    client.max_branches = _pos_int(profile, 'max_branches', 5)
    client.max_clients = _pos_int(profile, 'max_clients', 500)
    client.max_products = _pos_int(profile, 'max_products', 1000)
    client.max_storage_mb = _pos_int(profile, 'max_storage_mb', 1024)
    client.license_key = (profile.get('license_key') or '')[:128]
    client.license_plan = (profile.get('license_plan') or profile.get('license_type') or 'Standard')[:64]
    client.license_starts_at = parse_date(str(profile.get('license_starts_at') or '')) or None
    client.license_ends_at = parse_date(str(profile.get('license_ends_at') or '')) or None
    client.license_notes = profile.get('license_notes') or ''
    is_active = profile.get('is_active')
    if isinstance(is_active, str):
        is_active = is_active.strip().lower() in {'1', 'true', 'yes', 'active'}
    elif is_active is None:
        is_active = True
    client.is_active = bool(is_active)
    client.onboarding_completed_at = timezone.now()
    client.save()
    ensure_domain_for_client(client, domain_name=host)

    display = (admin_name or profile.get('admin_name') or profile.get('primary_contact') or org).strip() or email
    admin_payload = {'email': email, 'created': False}
    with tenant_context(client):
        from apps.users.models import Role, User
        from apps.tenancy.models import Company as CompanyModel

        co = CompanyModel.objects.order_by('created_at').first() or company
        user = User.objects.filter(email=email).first()
        created = False
        if not user:
            user = User(
                email=email,
                company=co,
                full_name=display[:255],
                role=Role.ADMIN,
                is_active=True,
                is_staff=True,
            )
            user.set_password(password)
            user.save()
            created = True
        else:
            user.full_name = display[:255]
            user.role = Role.ADMIN
            user.is_active = True
            user.is_staff = True
            if co and not user.company_id:
                user.company = co
            user.set_password(password)
            user.save()
        admin_payload = {
            'email': user.email,
            'created': created,
            'user_id': str(user.pk),
        }

    login_url = build_tenant_login_url(host=host, schema_name=client.schema_name or schema)
    return client, {
        'organization': org,
        'subdomain': sub,
        'schema_name': client.schema_name,
        'domain': host,
        'portal_host': host,
        'login_url': login_url,
        'admin': admin_payload,
    }


@transaction.atomic
def complete_onboarding(
    *,
    raw_token: str = '',
    organization_name: str,
    subdomain: str,
    admin_email: str | None = None,
    admin_password: str | None = None,
    admin_name: str = '',
    schema_name: str = '',
    domain: str = '',
    profile: dict | None = None,
) -> tuple[OnboardingToken | None, Client, dict]:
    """
    Self-register a company. Optional invite token is consumed when provided;
    the common public /onboard link works without a token.
    """
    invite = None
    enabled = None
    external_id = ''
    if (raw_token or '').strip():
        invite = get_usable_onboarding_token(raw_token)
        org_fallback = invite.customer_name
        enabled = invite.enabled_modules or None
        external_id = invite.payment_reference or f'onboard-{invite.id}'
        if not (organization_name or '').strip() and org_fallback:
            organization_name = org_fallback

    client, info = provision_self_service_tenant(
        organization_name=organization_name,
        subdomain=subdomain,
        admin_email=admin_email,
        admin_password=admin_password,
        admin_name=admin_name,
        schema_name=schema_name,
        domain=domain,
        profile=profile,
        external_id=external_id,
        enabled_modules=enabled,
    )

    if invite is not None:
        invite.status = OnboardingToken.Status.CONSUMED
        invite.consumed_at = timezone.now()
        invite.client = client
        invite.save(update_fields=['status', 'consumed_at', 'client', 'updated_at'])

    return invite, client, info
