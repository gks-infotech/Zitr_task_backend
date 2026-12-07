"""Helpers for Platform Admin audit logging (public schema)."""
from __future__ import annotations

from typing import Any

from django.utils import timezone

from apps.tenants.models import Client, PlatformAuditEvent
from apps.tenants.services import activate_public


def log_platform_event(
    *,
    action: str,
    actor=None,
    subject: str = '',
    detail: str = '',
    metadata: dict[str, Any] | None = None,
    at=None,
) -> PlatformAuditEvent:
    activate_public()
    actor_email = ''
    actor_name = ''
    if actor is not None:
        actor_email = (getattr(actor, 'email', None) or '')[:254]
        actor_name = (getattr(actor, 'name', None) or '')[:255]
    event = PlatformAuditEvent(
        action=(action or 'unknown')[:64],
        actor_email=actor_email,
        actor_name=actor_name,
        subject=(subject or '')[:255],
        detail=detail or '',
        metadata=metadata or {},
        created_at=at or timezone.now(),
    )
    event.save()
    return event


def ensure_audit_backfill_from_tenants() -> int:
    """
    One-time style backfill so Audit Logs is not empty on existing installs.
    Creates tenant.created rows for Clients that have no matching audit subject yet.
    """
    activate_public()
    created = 0
    existing = set(
        PlatformAuditEvent.objects.filter(action='tenant.created')
        .values_list('subject', flat=True)
    )
    for client in Client.objects.all().only('schema_name', 'name', 'subdomain', 'created_at', 'admin_email'):
        subject = client.schema_name or ''
        if not subject or subject in existing:
            continue
        PlatformAuditEvent.objects.create(
            action='tenant.created',
            actor_email='system@platform',
            actor_name='System',
            subject=subject,
            detail=f'Tenant “{client.name}” provisioned (schema {subject}).',
            metadata={
                'name': client.name,
                'subdomain': client.subdomain or '',
                'admin_email': client.admin_email or '',
                'source': 'backfill',
            },
            created_at=client.created_at or timezone.now(),
        )
        created += 1
    return created
