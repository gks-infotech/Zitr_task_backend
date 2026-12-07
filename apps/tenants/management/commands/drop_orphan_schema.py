"""
Safely drop a leftover PostgreSQL schema that is NOT (or no longer) a Client.

Use this to clean old/unrelated schemas such as ``nutrisys`` after moving to
unified multi-tenant tenancy.

  python manage.py drop_orphan_schema --schema nutrisys
  python manage.py drop_orphan_schema --schema nutrisys --force   # even if Client row exists
  python manage.py drop_orphan_schema --list-orphans
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.tenants.models import Client
from apps.tenants.services import activate_public, drop_client_and_schema, sanitize_schema_name


_PROTECTED = frozenset({'public', 'pg_catalog', 'information_schema', 'pg_toast'})


class Command(BaseCommand):
    help = 'Drop orphan / leftover tenant schemas (e.g. nutrisys) safely'

    def add_arguments(self, parser):
        parser.add_argument('--schema', default='', help='Schema name to drop')
        parser.add_argument(
            '--force',
            action='store_true',
            help='Also delete the Client registry row and drop its schema',
        )
        parser.add_argument(
            '--list-orphans',
            action='store_true',
            help='List PostgreSQL schemas that have no matching Client row',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Print actions without executing DROP',
        )

    def handle(self, *args, **options):
        activate_public()
        if options['list_orphans']:
            self._list_orphans()
            return

        raw = (options['schema'] or '').strip()
        if not raw:
            raise CommandError('Provide --schema NAME or --list-orphans')
        schema = sanitize_schema_name(raw)
        if schema in _PROTECTED:
            raise CommandError(f'Refusing to drop protected schema "{schema}"')

        client = Client.objects.filter(schema_name=schema).first()
        if client and not options['force']:
            raise CommandError(
                f'Schema "{schema}" is registered as Client id={client.id} ({client.name}). '
                f'Re-run with --force to delete the Client and drop the schema.'
            )

        if options['dry_run']:
            self.stdout.write(f'[dry-run] Would drop schema "{schema}"'
                              + (' and Client row' if client else ''))
            return

        if client:
            drop_client_and_schema(client)
            self.stdout.write(self.style.SUCCESS(
                f'Deleted Client and dropped schema "{schema}"'
            ))
            return

        with connection.cursor() as cursor:
            cursor.execute('SELECT schema_name FROM information_schema.schemata WHERE schema_name = %s', [schema])
            if not cursor.fetchone():
                self.stdout.write(self.style.WARNING(f'Schema "{schema}" does not exist.'))
                return
            cursor.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.stdout.write(self.style.SUCCESS(f'Dropped orphan schema "{schema}"'))

    def _list_orphans(self):
        registered = set(Client.objects.values_list('schema_name', flat=True))
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT schema_name
                FROM information_schema.schemata
                WHERE schema_name NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
                  AND schema_name NOT LIKE 'pg_%%'
                ORDER BY 1
                """
            )
            all_schemas = [r[0] for r in cursor.fetchall()]
        orphans = [s for s in all_schemas if s not in registered and s not in _PROTECTED]
        self.stdout.write('Registered Client schemas: ' + (', '.join(sorted(registered)) or '(none)'))
        self.stdout.write('Orphan schemas: ' + (', '.join(orphans) or '(none)'))
        if 'nutrisys' in all_schemas:
            note = 'registered Client' if 'nutrisys' in registered else 'orphan / leftover'
            self.stdout.write(self.style.WARNING(f'nutrisys present ({note})'))
