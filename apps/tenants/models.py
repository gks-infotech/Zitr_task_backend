"""
Public-schema tenant registry for Zitr Task (django-tenants).

Each Client owns one PostgreSQL schema. Org users and product data live
inside that schema (TENANT_APPS). SSO portal remains a separate database;
this Client.external_tenant_id mirrors the portal tenant id.
"""
from django.db import models
from django_tenants.models import DomainMixin, TenantMixin


class Client(TenantMixin):
    """
    One row per company in the Zitr Task database (public schema).
    schema_name should mirror the SSO portal schema_name when integrated.
    """

    name = models.CharField(max_length=255)
    external_tenant_id = models.CharField(
        max_length=64, unique=True, null=True, blank=True, db_index=True,
    )
    is_active = models.BooleanField(default=True)
    # Product feature entitlements (mirrored into in-schema Company on provision/sync)
    enabled_modules = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Controlled by provision helpers (create schema + migrate explicitly)
    auto_create_schema = False
    auto_drop_schema = False

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name} ({self.schema_name})'


class Domain(DomainMixin):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_primary', 'domain']

    def __str__(self):
        return self.domain
