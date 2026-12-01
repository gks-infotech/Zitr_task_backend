"""
Repair branch mirrors and multi-branch flag for integrated tenants.
Usage: python manage.py repair_branch_isolation [--company-slug tcs]
"""
from django.core.management.base import BaseCommand

from apps.tenancy.branch_sync import refresh_company_branches_from_central
from apps.tenancy.models import Company
from apps.users.user_access_sync import refresh_company_user_access_from_central


class Command(BaseCommand):
    help = 'Pull org units + user access from User service and enable multi-branch isolation.'

    def add_arguments(self, parser):
        parser.add_argument('--company-slug', type=str, default='')
        parser.add_argument('--all', action='store_true', help='Repair every integrated company')

    def handle(self, *args, **options):
        qs = Company.objects.exclude(external_tenant_id__isnull=True).exclude(external_tenant_id='')
        if options['company_slug']:
            qs = qs.filter(slug=options['company_slug'])
        elif not options['all']:
            self.stderr.write('Pass --company-slug <slug> or --all')
            return

        for company in qs:
            self.stdout.write(f'Repairing {company.slug} (tenant {company.external_tenant_id})...')
            org_ok = refresh_company_branches_from_central(company, force=True)
            user_ok = refresh_company_user_access_from_central(company, force=True)
            company.refresh_from_db()
            prefs = company.preferences or {}
            branch_count = company.branches.filter(is_active=True).count()
            self.stdout.write(
                f'  multi={prefs.get("multiple_branches_enabled")} branches={branch_count} '
                f'org_sync={org_ok} user_sync={user_ok}'
            )
