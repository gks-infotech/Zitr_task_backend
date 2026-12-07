"""
Automatically remove leftover Nutrisway / Nutriflare (and similar) tenant schemas.

Runs safely on startup / after shared migrate — no manual SQL required.
"""
from __future__ import annotations

import logging
import re

from django.db import connection

logger = logging.getLogger(__name__)

# Exact schema / subdomain names to purge from older clubbed setups
LEGACY_SCHEMA_NAMES = frozenset({
    'nutrisys',
    'nutrisway',
    'nutriflare',
    'tenant_nutrisaway',
    'tenant_nutrisys',
    'tenant_nutrisway',
    'tenant_nutriflare',
})

_NUTRI_RE = re.compile(r'(^|_)nutri(sys|sway|flare|saway)(_|$)', re.I)


def _is_legacy_schema(schema_name: str) -> bool:
    name = (schema_name or '').strip().lower()
    if not name or name in {'public', 'pg_catalog', 'information_schema', 'pg_toast'}:
        return False
    if name in LEGACY_SCHEMA_NAMES:
        return True
    return bool(_NUTRI_RE.search(name))


def purge_legacy_nutri_schemas(*, dry_run: bool = False) -> list[str]:
    """
    Drop Client rows + PostgreSQL schemas for Nutrisway/Nutriflare leftovers.
    Returns list of schema names acted on.
    """
    from apps.tenants.models import Client
    from apps.tenants.services import activate_public, drop_client_and_schema

    activate_public()
    removed: list[str] = []

    # 1) Registered clients matching legacy names
    for client in list(Client.objects.all()):
        if not _is_legacy_schema(client.schema_name) and not _is_legacy_schema(client.subdomain or ''):
            # Also match display names like "Nutrisway"
            name = (client.name or '').strip().lower()
            if 'nutrisway' not in name and 'nutriflare' not in name and 'nutrisys' not in name:
                continue
        schema = client.schema_name
        if dry_run:
            removed.append(schema)
            continue
        try:
            drop_client_and_schema(client)
            removed.append(schema)
            logger.info('Purged legacy tenant Client/schema %s', schema)
        except Exception:
            logger.exception('Failed purging legacy Client schema %s', schema)

    # 2) Orphan PostgreSQL schemas (no Client row)
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
              AND schema_name NOT LIKE 'pg_%%'
            """
        )
        schemas = [r[0] for r in cursor.fetchall()]

    registered = set(Client.objects.values_list('schema_name', flat=True))
    for schema in schemas:
        if schema in registered or not _is_legacy_schema(schema):
            continue
        if dry_run:
            removed.append(schema)
            continue
        try:
            with connection.cursor() as cursor:
                cursor.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            removed.append(schema)
            logger.info('Dropped orphan legacy schema %s', schema)
        except Exception:
            logger.exception('Failed dropping orphan legacy schema %s', schema)

    return sorted(set(removed))
