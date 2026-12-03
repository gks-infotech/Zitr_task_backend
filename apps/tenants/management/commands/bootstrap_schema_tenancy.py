"""
Bootstrap django-tenants for Zitr Task.

1) migrate_schemas --shared  (public: Client/Domain)
2) Create standalone Client + schema (default schema name from STANDALONE_SCHEMA_NAME)
3) migrate tenant apps into that schema
4) Ensure in-schema Company (+ optional admin user)

Usage:
  python manage.py bootstrap_schema_tenancy
  python manage.py bootstrap_schema_tenancy --schema club --name "Local Club"
  python manage.py bootstrap_schema_tenancy --external-tenant-id <uuid> --schema acme --name Acme
"""
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand

from apps.tenants.services import (
    activate_public,
    ensure_company_in_schema,
    ensure_domain_for_client,
    get_client_by_schema,
    sanitize_schema_name,
    tenant_context,
)
from apps.tenants.models import Client


class Command(BaseCommand):
    help = 'Bootstrap public + standalone/SSO company schema for Zitr Task'

    def add_arguments(self, parser):
        parser.add_argument(
            '--schema',
            default=getattr(settings, 'STANDALONE_SCHEMA_NAME', 'club'),
            help='PostgreSQL schema name for the bootstrap tenant',
        )
        parser.add_argument('--name', default='Local Club', help='Company display name')
        parser.add_argument(
            '--external-tenant-id',
            default='',
            help='SSO portal tenant id (optional for standalone)',
        )
        parser.add_argument(
            '--skip-shared-migrate',
            action='store_true',
            help='Skip migrate_schemas --shared',
        )

    def handle(self, *args, **options):
        schema = sanitize_schema_name(options['schema'])
        name = options['name']
        external_id = (options['external_tenant_id'] or '').strip() or None

        if not options['skip_shared_migrate']:
            self.stdout.write('Running shared migrations (public schema)...')
            call_command('migrate_schemas', shared=True, interactive=False, verbosity=1)

        activate_public()
        client = get_client_by_schema(schema)
        if not client:
            if external_id and Client.objects.filter(external_tenant_id=external_id).exists():
                client = Client.objects.get(external_tenant_id=external_id)
                self.stdout.write(self.style.WARNING(
                    f'Client already exists for external_tenant_id={external_id} '
                    f'(schema={client.schema_name}); reusing.'
                ))
            else:
                client = Client(
                    schema_name=schema,
                    name=name,
                    external_tenant_id=external_id,
                    is_active=True,
                    enabled_modules=[],
                )
                client.save()
                ensure_domain_for_client(client)
                self.stdout.write(self.style.SUCCESS(
                    f'Created Client schema_name={client.schema_name} id={client.id}'
                ))
        else:
            self.stdout.write(f'Client already exists: {client.schema_name}')

        self.stdout.write(f'Creating/migrating schema {client.schema_name}...')
        client.create_schema(check_if_exists=True)
        call_command(
            'migrate_schemas',
            schema_name=client.schema_name,
            interactive=False,
            verbosity=1,
        )

        with tenant_context(client):
            company = ensure_company_in_schema(client, name=name)
            self.stdout.write(self.style.SUCCESS(
                f'Company ready in schema {client.schema_name}: '
                f'id={company.id} name={company.name}'
            ))

        self.stdout.write(self.style.SUCCESS('Bootstrap complete.'))
        self.stdout.write(
            'Standalone login requires the connection to use this schema '
            f'(middleware activates via Domain or X-Tenant-Schema: {client.schema_name}).'
        )
