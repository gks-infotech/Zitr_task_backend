"""
Canonical migrate entrypoint for a clean or existing Zitr Task database.

Production / Jenkins should prefer this over bare ``migrate`` so the order is
explicit and documented:

  1. Shared (public): Client, Domain, contenttypes, sessions, celery beat, …
  2. Optionally bootstrap the standalone schema (local / single-tenant)
  3. Tenant migrations for every existing Client

Usage::

    python manage.py migrate_zitr_schemas
    python manage.py migrate_zitr_schemas --bootstrap-standalone
    python manage.py migrate_zitr_schemas --no-tenants   # shared only
"""
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Run django-tenants migrations in the correct shared → tenant order'

    def add_arguments(self, parser):
        parser.add_argument(
            '--no-tenants',
            action='store_true',
            help='Only run shared (public) migrations',
        )
        parser.add_argument(
            '--bootstrap-standalone',
            action='store_true',
            help=(
                'After shared migrate, ensure STANDALONE_SCHEMA_NAME Client exists '
                'and run tenant migrations for it (local / single-company deploys)'
            ),
        )

    def handle(self, *args, **options):
        self.stdout.write(self.style.MIGRATE_HEADING('1) Shared migrations (public schema)'))
        call_command('migrate_schemas', shared=True, interactive=False, verbosity=options.get('verbosity', 1))

        # Auto-remove Nutrisway / Nutriflare leftovers after public migrate
        try:
            from apps.tenants.legacy_cleanup import purge_legacy_nutri_schemas
            removed = purge_legacy_nutri_schemas()
            if removed:
                self.stdout.write(self.style.WARNING(
                    f'Purged legacy schemas: {", ".join(removed)}'
                ))
        except Exception as exc:
            self.stdout.write(self.style.WARNING(f'Legacy schema cleanup skipped: {exc}'))

        if options['bootstrap_standalone']:
            schema = getattr(settings, 'STANDALONE_SCHEMA_NAME', 'club')
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'2) Bootstrap standalone schema "{schema}"'
            ))
            call_command(
                'bootstrap_schema_tenancy',
                schema=schema,
                name=getattr(settings, 'STANDALONE_SCHEMA_NAME', 'Local Club').replace('_', ' ').title(),
                skip_shared_migrate=True,
                verbosity=options.get('verbosity', 1),
            )
            return

        if options['no_tenants']:
            self.stdout.write(self.style.SUCCESS('Shared migrations complete (--no-tenants).'))
            return

        self.stdout.write(self.style.MIGRATE_HEADING('2) Tenant migrations (all Client schemas)'))
        call_command('migrate_schemas', shared=False, interactive=False, verbosity=options.get('verbosity', 1))
        self.stdout.write(self.style.SUCCESS('All schema migrations complete.'))
