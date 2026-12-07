"""
Force-purge Nutrisway / Nutriflare leftover schemas.

  python manage.py purge_legacy_tenants
  python manage.py purge_legacy_tenants --dry-run
"""
from django.core.management.base import BaseCommand

from apps.tenants.legacy_cleanup import purge_legacy_nutri_schemas


class Command(BaseCommand):
    help = 'Delete Nutrisway / Nutriflare (and similar) leftover tenant schemas'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        removed = purge_legacy_nutri_schemas(dry_run=options['dry_run'])
        if not removed:
            self.stdout.write(self.style.SUCCESS('No legacy Nutrisway/Nutriflare schemas found.'))
            return
        prefix = '[dry-run] would remove' if options['dry_run'] else 'Removed'
        self.stdout.write(self.style.WARNING(f'{prefix}: {", ".join(removed)}'))
