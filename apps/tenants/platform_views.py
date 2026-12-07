"""
Public-schema Platform Admin + payment onboarding APIs.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.tenants.models import Client, Domain, OnboardingToken, PlatformAdmin, PlatformAuditEvent
from apps.tenants.onboarding import (
    build_tenant_login_url,
    complete_onboarding,
    create_onboarding_token,
    get_usable_onboarding_token,
    normalize_subdomain,
    onboarding_link_for_token,
    validate_schema_name,
    validate_subdomain,
)
from apps.tenants.platform_audit import ensure_audit_backfill_from_tenants, log_platform_event
from apps.tenants.platform_auth import (
    IsPlatformAdmin,
    PlatformJWTAuthentication,
    authenticate_platform_admin,
    issue_platform_tokens,
)

logger = logging.getLogger(__name__)


class PlatformAdminTokenGenerator(PasswordResetTokenGenerator):
    """Token generator that works with PlatformAdmin (not AUTH_USER_MODEL)."""

    def _make_hash_value(self, user, timestamp):
        login_timestamp = (
            '' if user.last_login is None
            else user.last_login.replace(microsecond=0, tzinfo=None)
        )
        email = getattr(user, 'email', '') or ''
        return f'{user.pk}{user.password}{login_timestamp}{timestamp}{email}'


platform_password_reset_token = PlatformAdminTokenGenerator()


def _platform_frontend_base() -> str:
    raw = (
        getattr(settings, 'FRONTEND_URL', None)
        or getattr(settings, 'PUBLIC_APP_URL', None)
        or ''
    )
    return str(raw).strip().rstrip('/') or 'http://localhost:3012'


def _build_platform_password_reset_url(uid: str, token: str) -> str:
    query = urlencode({'mode': 'reset', 'uid': uid, 'token': token})
    return f'{_platform_frontend_base()}/platform/login?{query}'


def _validate_platform_new_password(password: str, confirm: str) -> str | None:
    if password != confirm:
        return 'Passwords do not match.'
    if len(password) < 8:
        return 'Password must be at least 8 characters and include uppercase, lowercase, and a number.'
    if not (
        any(c.isupper() for c in password)
        and any(c.islower() for c in password)
        and any(c.isdigit() for c in password)
    ):
        return 'Password must be at least 8 characters and include uppercase, lowercase, and a number.'
    return None
from apps.tenants.services import (
    activate_public,
    drop_client_and_schema,
    ensure_domain_for_client,
    for_each_active_client,
    provision_tenant,
    sanitize_schema_name,
    tenant_context,
)

DEFAULT_SEAT_LIMIT = 10


def _user_count_for_client(client: Client) -> int:
    try:
        with tenant_context(client):
            from apps.users.models import User
            return User.objects.count()
    except Exception:
        return 0


def _parse_domain_input(raw: str, apex: str) -> tuple[str, str]:
    """
    Accept short slug (mach10) or full host.
    Returns (subdomain_slug, primary_host).
    """
    value = (raw or '').strip().lower().split(':')[0]
    apex = (apex or 'localhost').strip().lower().split(':')[0]
    if not value:
        raise ValueError('domain is required.')
    if '.' in value:
        host = value
        sub = value.split('.')[0]
    else:
        sub = value
        host = f'{sub}.{apex}'
    return sub, host


def _serialize_tenant(client: Client) -> dict:
    primary = client.domains.filter(is_primary=True).first() or client.domains.first()
    user_count = _user_count_for_client(client)
    sub = client.subdomain or (client.schema_name or '').replace('_', '-')
    apex = getattr(settings, 'PUBLIC_TENANT_DOMAIN', 'localhost')
    portal_host = (primary.domain if primary else None) or f'{sub}.{apex}'
    portal_host = (portal_host or '').strip().lower().split(':')[0]
    login_url = build_tenant_login_url(host=portal_host, schema_name=client.schema_name or '')
    logo_url = ''
    try:
        if client.logo:
            logo_url = client.logo.url
    except Exception:
        logo_url = ''
    return {
        'id': client.id,
        'name': client.name,
        'schema_name': client.schema_name,
        'subdomain': client.subdomain or sub,
        'domain': primary.domain if primary else portal_host,
        'portal_host': portal_host,
        'portal_url': login_url,
        'login_url': login_url,
        'is_active': client.is_active,
        'status': 'Active' if client.is_active else 'Inactive',
        'user_count': user_count,
        'seat_limit': client.seat_limit or DEFAULT_SEAT_LIMIT,
        'max_users': client.seat_limit or DEFAULT_SEAT_LIMIT,
        'max_branches': getattr(client, 'max_branches', None) or 5,
        'max_clients': getattr(client, 'max_clients', None) or 500,
        'max_products': getattr(client, 'max_products', None) or 1000,
        'max_storage_mb': getattr(client, 'max_storage_mb', None) or 1024,
        'enabled_modules': client.enabled_modules,
        'onboarding_completed_at': client.onboarding_completed_at,
        'created_at': client.created_at,
        'legal_name': client.legal_name,
        'industry_type': client.industry_type,
        'address': client.address,
        'country': client.country,
        'timezone': client.timezone,
        'logo_url': logo_url,
        'primary_contact': client.primary_contact,
        'contact_email': client.contact_email,
        'contact_phone': client.contact_phone,
        'admin_email': client.admin_email,
        'license_key': getattr(client, 'license_key', '') or '',
        'license_plan': client.license_plan,
        'license_starts_at': client.license_starts_at,
        'license_ends_at': client.license_ends_at,
        'license_notes': client.license_notes,
    }


class PlatformLoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        email = (request.data.get('email') or '').strip()
        password = request.data.get('password') or ''
        try:
            admin = authenticate_platform_admin(email, password)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_401_UNAUTHORIZED)
        tokens = issue_platform_tokens(admin)
        try:
            log_platform_event(
                action='platform.login',
                actor=admin,
                subject=admin.email,
                detail=f'Platform admin signed in ({admin.email}).',
            )
        except Exception:
            pass
        return Response({
            **tokens,
            'admin': {
                'id': str(admin.id),
                'email': admin.email,
                'name': admin.name,
                'is_superadmin': admin.is_superadmin,
            },
        })


class PlatformPasswordResetRequestView(APIView):
    """Request a Platform Admin password reset (public schema)."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        from apps.users.email_service import email_configured, send_password_reset_email

        activate_public()
        email = (request.data.get('email') or '').strip().lower()
        if not email:
            return Response({'detail': 'Enter the email address for your account.'}, status=status.HTTP_400_BAD_REQUEST)

        payload = {
            'detail': (
                'If a Platform Admin account exists for that email, password reset '
                'instructions have been sent. Check your inbox (and spam folder).'
            ),
            'email_sent': False,
        }

        admin = PlatformAdmin.objects.filter(email__iexact=email, is_active=True).first()
        if not admin:
            return Response(payload, status=status.HTTP_200_OK)

        uid = urlsafe_base64_encode(force_bytes(str(admin.pk)))
        token = platform_password_reset_token.make_token(admin)
        reset_url = _build_platform_password_reset_url(uid, token)
        logger.info('Platform password reset requested for %s (uid=%s)', email, uid)

        # Never return uid/token for an inline form — reset UI opens only from the link.
        if email_configured():
            sent = send_password_reset_email(
                to_email=admin.email,
                reset_url=reset_url,
                user_name=admin.name or admin.email,
            )
            payload['email_sent'] = sent
            if sent:
                payload['detail'] = (
                    'A password reset link has been sent to your email. '
                    'Please check your inbox and follow the link to reset your password.'
                )
                return Response(payload, status=status.HTTP_200_OK)

            logger.error('Platform password reset email failed for %s', email)
            # Local DEBUG only: expose the same emailed link so quota/SMTP outages
            # can still be tested without unlocking the form on this page.
            if settings.DEBUG:
                logger.warning('DEBUG fallback reset link for %s: %s', email, reset_url)
                payload['detail'] = (
                    'Email could not be delivered right now (mail provider limit or SMTP error). '
                    'Open the reset link below — the same link that would have been emailed.'
                )
                payload['reset_url'] = reset_url
                return Response(payload, status=status.HTTP_200_OK)

            payload['detail'] = (
                'We could not send the reset email right now. '
                'Please try again in a few minutes or contact support.'
            )
            return Response(payload, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        logger.warning('SMTP not configured — platform password reset email not sent for %s', email)
        if settings.DEBUG:
            logger.warning('DEBUG fallback reset link for %s: %s', email, reset_url)
            payload['detail'] = (
                'Password reset email is not configured. '
                'Open the reset link below (local DEBUG only).'
            )
            payload['reset_url'] = reset_url
            return Response(payload, status=status.HTTP_200_OK)

        payload['detail'] = (
            'Password reset email is not configured on this server. '
            'Please contact your administrator.'
        )
        return Response(payload, status=status.HTTP_503_SERVICE_UNAVAILABLE)


class PlatformPasswordResetConfirmView(APIView):
    """Confirm Platform Admin password reset with uid + token."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        activate_public()
        uid = (request.data.get('uid') or '').strip()
        token = (request.data.get('token') or '').strip()
        new_password = request.data.get('new_password') or ''
        confirm_password = request.data.get('confirm_password') or ''

        err = _validate_platform_new_password(new_password, confirm_password)
        if err:
            return Response({'detail': err}, status=status.HTTP_400_BAD_REQUEST)
        if not uid or not token:
            return Response(
                {'detail': 'Invalid or expired reset link. Request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            admin_id = force_str(urlsafe_base64_decode(uid))
            admin = PlatformAdmin.objects.get(pk=admin_id, is_active=True)
        except (PlatformAdmin.DoesNotExist, ValueError, TypeError, OverflowError):
            return Response(
                {'detail': 'Invalid or expired reset link. Request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not platform_password_reset_token.check_token(admin, token):
            return Response(
                {'detail': 'Invalid or expired reset link. Request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        admin.set_password(new_password)
        admin.save(update_fields=['password', 'updated_at'])
        try:
            log_platform_event(
                action='platform.password_reset',
                actor=admin,
                subject=admin.email,
                detail=f'Platform admin password reset ({admin.email}).',
            )
        except Exception:
            pass
        return Response({'detail': 'Password updated. You can sign in now.'}, status=status.HTTP_200_OK)


class PlatformMeView(APIView):
    authentication_classes = [PlatformJWTAuthentication]
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        admin = request.user
        return Response({
            'id': str(admin.id),
            'email': admin.email,
            'name': admin.name,
            'is_superadmin': admin.is_superadmin,
        })


class PlatformTenantListView(APIView):
    authentication_classes = [PlatformJWTAuthentication]
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        activate_public()
        clients = list(Client.objects.all().order_by('-created_at'))
        rows = [_serialize_tenant(c) for c in clients]
        active = sum(1 for r in rows if r['is_active'])
        total_users = sum(r['user_count'] for r in rows)
        return Response({
            'results': rows,
            'count': len(rows),
            'summary': {
                'total_tenants': len(rows),
                'active_tenants': active,
                'total_users': total_users,
            },
        })

    def post(self, request):
        """Create tenant in public + provision isolated company schema."""
        activate_public()
        from django.conf import settings
        from django.utils import timezone
        from django.utils.dateparse import parse_date

        data = request.data
        name = (data.get('name') or data.get('company_name') or data.get('organization_name') or '').strip()
        schema_raw = (data.get('schema_name') or '').strip().lower()
        domain_raw = (data.get('domain') or data.get('subdomain') or '').strip()
        admin_email = (data.get('admin_email') or '').strip().lower() or None
        admin_password = data.get('admin_password') or None
        admin_name = (data.get('admin_name') or data.get('primary_contact') or name or '').strip()

        enabled_modules = data.get('enabled_modules')
        if hasattr(data, 'getlist'):
            listed = data.getlist('enabled_modules')
            if listed:
                enabled_modules = listed
        if isinstance(enabled_modules, str):
            raw_mods = (data.get('enabled_modules_json') or enabled_modules or '').strip()
            try:
                import json
                enabled_modules = json.loads(raw_mods) if raw_mods.startswith('[') else [enabled_modules]
            except Exception:
                enabled_modules = [enabled_modules] if enabled_modules else []

        if not name:
            return Response({'detail': 'Company name is required.'}, status=status.HTTP_400_BAD_REQUEST)
        if not domain_raw:
            return Response({'detail': 'Domain is required.'}, status=status.HTTP_400_BAD_REQUEST)

        apex = getattr(settings, 'PUBLIC_TENANT_DOMAIN', 'localhost')
        try:
            sub, host = _parse_domain_input(domain_raw, apex)
            # Prefer explicit schema_name when provided
            if schema_raw:
                schema = sanitize_schema_name(schema_raw)
                if len(schema) < 3 or not re.fullmatch(r'[a-z][a-z0-9_]*', schema):
                    raise ValueError('Schema name: min 3 chars, lowercase letters, numbers, underscores.')
            else:
                schema = sanitize_schema_name(sub.replace('-', '_'))
            # Validate subdomain uniqueness via domain slug
            validate_subdomain(sub)
            if Client.objects.filter(schema_name=schema).exists():
                raise ValueError(f'Schema "{schema}" is already taken.')
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        def _pos_int(key, default):
            raw = data.get(key)
            if raw in (None, ''):
                return default
            try:
                return max(1, int(raw))
            except (TypeError, ValueError):
                return default

        seat_limit = _pos_int('max_users', _pos_int('seat_limit', DEFAULT_SEAT_LIMIT))
        max_branches = _pos_int('max_branches', 5)
        max_clients = _pos_int('max_clients', 500)
        max_products = _pos_int('max_products', 1000)
        max_storage_mb = _pos_int('max_storage_mb', 1024)

        is_active = data.get('is_active')
        if isinstance(is_active, str):
            is_active = is_active.strip().lower() in {'1', 'true', 'yes', 'active'}
        elif is_active is None:
            is_active = True

        external_id = (data.get('external_tenant_id') or f'platform-{schema}')[:64]
        logo_file = request.FILES.get('logo')

        try:
            client, company, created = provision_tenant(
                external_tenant_id=external_id,
                name=name,
                schema_name=schema,
                enabled_modules=enabled_modules,
                domain_name=apex,
                run_migrations=True,
            )
            client.subdomain = sub
            client.legal_name = (data.get('legal_name') or '')[:255]
            client.industry_type = (data.get('industry_type') or '')[:100]
            client.address = data.get('address') or ''
            client.country = (data.get('country') or 'India')[:100]
            client.timezone = (data.get('timezone') or 'Asia/Kolkata')[:64]
            client.primary_contact = (data.get('primary_contact') or '')[:255]
            client.contact_email = (data.get('contact_email') or '')[:254]
            client.contact_phone = (data.get('contact_phone') or '')[:40]
            client.admin_email = (admin_email or '')[:254]
            client.seat_limit = seat_limit
            client.max_branches = max_branches
            client.max_clients = max_clients
            client.max_products = max_products
            client.max_storage_mb = max_storage_mb
            client.license_key = (data.get('license_key') or '')[:128]
            client.license_plan = (data.get('license_plan') or data.get('license_type') or 'Standard')[:64]
            client.license_starts_at = parse_date(str(data.get('license_starts_at') or '')) or None
            client.license_ends_at = parse_date(str(data.get('license_ends_at') or '')) or None
            client.license_notes = data.get('license_notes') or ''
            client.is_active = bool(is_active)
            client.onboarding_completed_at = timezone.now()
            if logo_file:
                client.logo = logo_file
            client.save()
            ensure_domain_for_client(client, domain_name=host)

            admin_payload = None
            if admin_email and admin_password:
                with tenant_context(client):
                    from apps.users.models import Role, User
                    from apps.tenancy.models import Company as CompanyModel
                    co = CompanyModel.objects.order_by('created_at').first() or company
                    user = User.objects.filter(email=admin_email).first()
                    if not user:
                        user = User(
                            email=admin_email,
                            company=co,
                            full_name=(admin_name or name)[:255],
                            role=Role.ADMIN,
                            is_active=True,
                            is_staff=True,
                        )
                        user.set_password(admin_password)
                        user.save()
                        admin_payload = {'email': user.email, 'created': True, 'user_id': str(user.pk)}
                    else:
                        user.set_password(admin_password)
                        user.role = Role.ADMIN
                        user.is_active = True
                        user.save()
                        admin_payload = {'email': user.email, 'created': False, 'user_id': str(user.pk)}
        except Exception as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            log_platform_event(
                action='tenant.created' if created else 'tenant.updated',
                actor=request.user,
                subject=client.schema_name,
                detail=(
                    f'Tenant “{client.name}” {"created" if created else "updated"} '
                    f'(schema {client.schema_name}).'
                ),
                metadata={
                    'name': client.name,
                    'subdomain': client.subdomain or '',
                    'admin_email': client.admin_email or '',
                },
            )
        except Exception:
            pass

        return Response({
            'detail': 'Tenant created.' if created else 'Tenant updated.',
            'tenant': _serialize_tenant(client),
            'admin': admin_payload,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class PlatformTenantDetailView(APIView):
    authentication_classes = [PlatformJWTAuthentication]
    permission_classes = [IsPlatformAdmin]

    def get(self, request, schema_name: str):
        activate_public()
        client = Client.objects.filter(schema_name=schema_name).first()
        if not client:
            return Response({'detail': 'Tenant not found.'}, status=status.HTTP_404_NOT_FOUND)
        payload = _serialize_tenant(client)
        payload['domains'] = list(Domain.objects.filter(tenant=client).values('domain', 'is_primary'))
        return Response(payload)

    def delete(self, request, schema_name: str):
        activate_public()
        client = Client.objects.filter(schema_name=schema_name).first()
        if not client:
            return Response({'detail': 'Tenant not found.'}, status=status.HTTP_404_NOT_FOUND)
        if schema_name in {'public'}:
            return Response({'detail': 'Cannot drop public schema.'}, status=status.HTTP_400_BAD_REQUEST)
        snapshot = {
            'name': client.name,
            'schema_name': client.schema_name,
            'subdomain': client.subdomain or '',
        }
        drop_client_and_schema(client)
        try:
            log_platform_event(
                action='tenant.deleted',
                actor=request.user,
                subject=snapshot['schema_name'],
                detail=f'Tenant “{snapshot["name"]}” deleted (schema {snapshot["schema_name"]}).',
                metadata=snapshot,
            )
        except Exception:
            pass
        return Response(status=status.HTTP_204_NO_CONTENT)


class PlatformAuditListView(APIView):
    authentication_classes = [PlatformJWTAuthentication]
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        activate_public()
        try:
            ensure_audit_backfill_from_tenants()
        except Exception:
            pass
        limit = 100
        try:
            limit = min(max(int(request.query_params.get('limit') or 100), 1), 500)
        except (TypeError, ValueError):
            limit = 100
        rows = list(PlatformAuditEvent.objects.all()[:limit])
        return Response({
            'count': PlatformAuditEvent.objects.count(),
            'results': [
                {
                    'id': str(ev.id),
                    'action': ev.action,
                    'actor_email': ev.actor_email,
                    'actor_name': ev.actor_name,
                    'subject': ev.subject,
                    'detail': ev.detail,
                    'metadata': ev.metadata or {},
                    'created_at': ev.created_at.isoformat() if ev.created_at else None,
                }
                for ev in rows
            ],
        })


def _frontend_base_from_request(request) -> str:
    """Prefer admin UI origin so invite links match the live FE port/host."""
    explicit = (
        (request.data.get('frontend_base') if hasattr(request, 'data') else None)
        or request.query_params.get('frontend_base')
        or request.META.get('HTTP_ORIGIN')
        or request.META.get('HTTP_REFERER')
        or ''
    )
    raw = str(explicit or '').strip()
    if not raw:
        return ''
    try:
        from urllib.parse import urlparse
        parsed = urlparse(raw)
        if parsed.scheme and parsed.netloc:
            return f'{parsed.scheme}://{parsed.netloc}'
    except Exception:
        return ''
    return ''


class PlatformCreateOnboardingLinkView(APIView):
    """Platform admin issues a post-payment onboarding link."""

    authentication_classes = [PlatformJWTAuthentication]
    permission_classes = [IsPlatformAdmin]

    def post(self, request):
        email = (request.data.get('email') or '').strip().lower()
        customer_name = (request.data.get('customer_name') or request.data.get('label') or '').strip()
        frontend_base = (request.data.get('frontend_base') or '').strip() or _frontend_base_from_request(request)
        # Open share links are allowed without email — customer fills admin email on the form.
        try:
            invite = create_onboarding_token(
                email=email,
                customer_name=customer_name or 'Customer invite',
                payment_reference=request.data.get('payment_reference') or '',
                plan_code=request.data.get('plan_code') or '',
                enabled_modules=request.data.get('enabled_modules'),
                expires_in_days=request.data.get('expires_in_days') or 14,
                created_by=request.user,
                metadata=request.data.get('metadata') or {},
            )
        except Exception as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'id': str(invite.id),
            'token': invite.token,
            'email': invite.email,
            'customer_name': invite.customer_name,
            'status': invite.status,
            'expires_at': invite.expires_at,
            'onboarding_url': onboarding_link_for_token(invite, frontend_base=frontend_base),
        }, status=status.HTTP_201_CREATED)

    def get(self, request):
        activate_public()
        frontend_base = _frontend_base_from_request(request)
        qs = list(OnboardingToken.objects.select_related('client').all()[:100])
        results = []
        for t in qs:
            t.mark_expired_if_needed()
            client = t.client
            pending_and_valid = t.status == OnboardingToken.Status.PENDING and t.is_usable
            results.append({
                'id': str(t.id),
                'email': t.email,
                # Referral / label at invite creation time
                'customer_name': t.customer_name,
                'referral_name': t.customer_name,
                'status': t.status,
                'payment_reference': t.payment_reference,
                'expires_at': t.expires_at,
                'consumed_at': t.consumed_at,
                # Names chosen by invitee when they completed onboarding
                'client_id': client.id if client else None,
                'client_name': client.name if client else None,
                'client_schema': client.schema_name if client else None,
                'client_subdomain': client.subdomain if client else None,
                'is_copyable': pending_and_valid,
                'onboarding_url': (
                    onboarding_link_for_token(t, frontend_base=frontend_base)
                    if pending_and_valid
                    else None
                ),
            })
        return Response({'results': results})


class OnboardingValidateView(APIView):
    """Public: validate a payment onboarding token before the create-org form."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        raw = (request.query_params.get('token') or '').strip()
        try:
            invite = get_usable_onboarding_token(raw)
        except ValueError as exc:
            return Response({'detail': str(exc), 'valid': False}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'valid': True,
            'email': invite.email,
            'customer_name': invite.customer_name,
            'plan_code': invite.plan_code,
            'expires_at': invite.expires_at,
        })


class OnboardingCompleteView(APIView):
    """
    Public self-registration (common /onboard link). Optional invite token is
    accepted for backwards compatibility but not required.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        data = request.data
        raw = (data.get('token') or '').strip()
        org = (data.get('organization_name') or data.get('name') or data.get('company_name') or '').strip()
        sub = (data.get('subdomain') or data.get('domain') or '').strip()
        admin_email = (data.get('admin_email') or '').strip() or None
        admin_password = data.get('admin_password') or None
        admin_name = (data.get('admin_name') or data.get('primary_contact') or '').strip()
        profile = {
            'name': org,
            'legal_name': data.get('legal_name') or '',
            'industry_type': data.get('industry_type') or '',
            'address': data.get('address') or '',
            'country': data.get('country') or 'India',
            'timezone': data.get('timezone') or 'Asia/Kolkata',
            'schema_name': data.get('schema_name') or '',
            'domain': data.get('domain') or sub,
            'primary_contact': data.get('primary_contact') or admin_name,
            'contact_email': data.get('contact_email') or admin_email or '',
            'contact_phone': data.get('contact_phone') or '',
            'admin_email': admin_email or '',
            'admin_password': admin_password or '',
            'admin_name': admin_name,
            'max_users': data.get('max_users') or data.get('seat_limit'),
            'seat_limit': data.get('seat_limit') or data.get('max_users'),
            'max_branches': data.get('max_branches'),
            'max_clients': data.get('max_clients'),
            'max_products': data.get('max_products'),
            'max_storage_mb': data.get('max_storage_mb'),
            'license_key': data.get('license_key') or '',
            'license_plan': data.get('license_plan') or data.get('license_type') or 'Standard',
            'license_starts_at': data.get('license_starts_at') or '',
            'license_ends_at': data.get('license_ends_at') or '',
            'license_notes': data.get('license_notes') or '',
            'is_active': data.get('is_active', True),
        }
        try:
            _invite, client, info = complete_onboarding(
                raw_token=raw,
                organization_name=org,
                subdomain=sub,
                admin_email=admin_email,
                admin_password=admin_password,
                admin_name=admin_name,
                schema_name=(data.get('schema_name') or ''),
                domain=(data.get('domain') or sub),
                profile=profile,
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        try:
            log_platform_event(
                action='tenant.self_registered',
                actor=None,
                subject=client.schema_name,
                detail=f'Company “{client.name}” self-registered (schema {client.schema_name}).',
                metadata={
                    'name': client.name,
                    'subdomain': client.subdomain or '',
                    'admin_email': admin_email,
                },
            )
        except Exception:
            pass
        serialized = _serialize_tenant(client)
        return Response({
            'detail': 'Organization provisioned.',
            'tenant': serialized,
            'admin': info.get('admin'),
            'login_url': info.get('login_url') or serialized.get('login_url'),
            'login_hint': (
                f"Sign in on subdomain host {info.get('domain')} "
                f"or open {info.get('login_url')}"
            ),
        }, status=status.HTTP_201_CREATED)


class SubdomainAvailabilityView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        raw = (request.query_params.get('subdomain') or request.query_params.get('schema') or '').strip()
        check = (request.query_params.get('check') or 'subdomain').strip().lower()
        if check == 'schema':
            try:
                schema = validate_schema_name(raw)
                return Response({'schema_name': schema, 'available': True})
            except ValueError as exc:
                return Response({
                    'schema_name': sanitize_schema_name(raw),
                    'available': False,
                    'detail': str(exc),
                })
        try:
            sub = validate_subdomain(raw)
            return Response({'subdomain': sub, 'available': True})
        except ValueError as exc:
            return Response({
                'subdomain': normalize_subdomain(raw),
                'available': False,
                'detail': str(exc),
            })


class PlatformHealthTenantsView(APIView):
    """Lightweight active-tenant count for ops."""

    authentication_classes = [PlatformJWTAuthentication]
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        clients = for_each_active_client()
        return Response({'active_tenants': len(clients)})
