"""
Public-schema registry for the unified Zitr Task multi-tenant app.

Lives only in ``public``:
  - Client / Domain — company registry + subdomain → schema mapping
  - PlatformAdmin — SaaS operators (not company users)
  - OnboardingToken — post-payment invite links that create a company schema

Company operational data (users, tasks, …) lives in each Client's private schema.
"""
from __future__ import annotations

import secrets
import uuid

from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone
from django_tenants.models import DomainMixin, TenantMixin


RESERVED_SUBDOMAINS = frozenset({
    'public', 'www', 'admin', 'platform', 'api', 'app', 'static', 'media',
    'mail', 'ftp', 'cdn', 'status', 'club',
    # Legacy clubbed brands — never allow re-creation
    'nutrisys', 'nutrisway', 'nutriflare',
})


class Client(TenantMixin):
    """One company / tenant. ``schema_name`` is the dedicated PostgreSQL schema."""

    name = models.CharField(max_length=255)
    # Human-facing subdomain slug (e.g. acme → acme.localhost / acme.zitrapps.com)
    subdomain = models.SlugField(max_length=63, unique=True, null=True, blank=True, db_index=True)
    # Optional legacy / external id (payment ref, old SSO tenant id, etc.)
    external_tenant_id = models.CharField(
        max_length=64, unique=True, null=True, blank=True, db_index=True,
    )
    is_active = models.BooleanField(default=True)
    enabled_modules = models.JSONField(default=list, blank=True)
    onboarding_completed_at = models.DateTimeField(null=True, blank=True)

    # --- Platform Admin company profile (public registry) ---
    legal_name = models.CharField(max_length=255, blank=True, default='')
    industry_type = models.CharField(max_length=100, blank=True, default='')
    address = models.TextField(blank=True, default='')
    country = models.CharField(max_length=100, blank=True, default='India')
    timezone = models.CharField(max_length=64, blank=True, default='Asia/Kolkata')
    logo = models.ImageField(upload_to='tenant_logos/', blank=True, null=True)
    primary_contact = models.CharField(max_length=255, blank=True, default='')
    contact_email = models.EmailField(blank=True, default='')
    contact_phone = models.CharField(max_length=40, blank=True, default='')
    admin_email = models.EmailField(blank=True, default='')
    seat_limit = models.PositiveIntegerField(default=10)  # max users
    max_branches = models.PositiveIntegerField(default=5)
    max_clients = models.PositiveIntegerField(default=500)
    max_products = models.PositiveIntegerField(default=1000)
    max_storage_mb = models.PositiveIntegerField(default=1024)
    license_key = models.CharField(max_length=128, blank=True, default='')
    license_plan = models.CharField(max_length=64, blank=True, default='Standard')
    license_starts_at = models.DateField(null=True, blank=True)
    license_ends_at = models.DateField(null=True, blank=True)
    license_notes = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    auto_create_schema = False
    auto_drop_schema = False

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.schema_name})'


class Domain(DomainMixin):
    """Host / subdomain mapping → Client (django-tenants DomainMixin)."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_primary', 'domain']

    def __str__(self):
        return self.domain


class PlatformAdmin(models.Model):
    """
    Platform operator account stored in ``public``.

    Separate from tenant ``users.User`` (AUTH_USER_MODEL lives in company schemas).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True, db_index=True)
    name = models.CharField(max_length=255, blank=True, default='')
    password = models.CharField(max_length=128)
    is_active = models.BooleanField(default=True)
    is_superadmin = models.BooleanField(default=True)
    last_login = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['email']
        verbose_name = 'platform admin'
        verbose_name_plural = 'platform admins'

    def __str__(self):
        return self.email

    def set_password(self, raw_password: str) -> None:
        self.password = make_password(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password(raw_password, self.password)

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False


class OnboardingToken(models.Model):
    """
    Post-payment invite stored in ``public``.

    Flow: payment succeeds → token issued → customer opens link → Platform /
    self-service form creates Client + Domain + company schema → token consumed.
    """

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        CONSUMED = 'consumed', 'Consumed'
        EXPIRED = 'expired', 'Expired'
        REVOKED = 'revoked', 'Revoked'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    token = models.CharField(max_length=64, unique=True, db_index=True, editable=False)
    email = models.EmailField(db_index=True)
    customer_name = models.CharField(max_length=255, blank=True, default='')
    payment_reference = models.CharField(max_length=128, blank=True, default='', db_index=True)
    plan_code = models.CharField(max_length=64, blank=True, default='')
    enabled_modules = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True,
    )
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    client = models.ForeignKey(
        Client, null=True, blank=True, on_delete=models.SET_NULL, related_name='onboarding_tokens',
    )
    created_by = models.ForeignKey(
        PlatformAdmin, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='onboarding_tokens_created',
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.email} ({self.status})'

    def save(self, *args, **kwargs):
        if not self.token:
            self.token = secrets.token_urlsafe(32)[:64]
        super().save(*args, **kwargs)

    @property
    def is_usable(self) -> bool:
        if self.status != self.Status.PENDING:
            return False
        if self.expires_at and self.expires_at <= timezone.now():
            return False
        return True

    def mark_expired_if_needed(self) -> bool:
        if self.status == self.Status.PENDING and self.expires_at <= timezone.now():
            self.status = self.Status.EXPIRED
            self.save(update_fields=['status', 'updated_at'])
            return True
        return False


class PlatformAuditEvent(models.Model):
    """Immutable platform-level activity log (public schema)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    action = models.CharField(max_length=64, db_index=True)
    actor_email = models.EmailField(blank=True, default='')
    actor_name = models.CharField(max_length=255, blank=True, default='')
    subject = models.CharField(max_length=255, blank=True, default='', db_index=True)
    detail = models.TextField(blank=True, default='')
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'platform audit event'
        verbose_name_plural = 'platform audit events'

    def __str__(self):
        return f'{self.action} · {self.subject or self.actor_email}'
