from django.core.management.base import BaseCommand

from apps.rbac.services import seed_company_rbac, seed_role_permission_defaults
from apps.tenancy.models import Company


class Command(BaseCommand):
    help = 'Seed Zitrflow permission catalog, role defaults, and per-company RolePermission rows.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--company-id',
            type=str,
            default='',
            help='Only seed RolePermission for this company UUID',
        )

    def handle(self, *args, **options):
        n_defaults = seed_role_permission_defaults()
        self.stdout.write(self.style.SUCCESS(f'Seeded role defaults (new rows~{n_defaults})'))

        qs = Company.objects.all()
        company_id = options.get('company_id') or ''
        if company_id:
            qs = qs.filter(pk=company_id)

        total = 0
        for company in qs:
            created = seed_company_rbac(company)
            total += created
            self.stdout.write(f'  {company.name}: +{created} RolePermission rows')
        self.stdout.write(self.style.SUCCESS(f'Done. Created {total} company role-permission rows.'))
