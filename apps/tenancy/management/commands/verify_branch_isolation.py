"""
Verify branch isolation for a tenant using live DB records.

Usage: python manage.py verify_branch_isolation --company-slug tcs
"""
from django.core.management.base import BaseCommand
from django.test import RequestFactory

from apps.product_types.models import ProductType, WorkflowTemplate
from apps.tenancy.branch_scope import attach_branch_context, apply_branch_scope, branches_payload
from apps.tenancy.models import Branch, Company
from apps.users.models import User


class Command(BaseCommand):
    help = 'Verify multi-branch isolation for admin / single-unit users.'

    def add_arguments(self, parser):
        parser.add_argument('--company-slug', type=str, required=True)

    def handle(self, *args, **options):
        company = Company.objects.filter(slug=options['company_slug']).first()
        if not company:
            self.stderr.write(self.style.ERROR(f'Company {options["company_slug"]!r} not found'))
            return

        prefs = company.preferences or {}
        branches = list(Branch.objects.filter(company=company, is_active=True).order_by('name'))
        self.stdout.write(
            f'{company.slug}: multi={prefs.get("multiple_branches_enabled")} branches={len(branches)}'
        )
        for b in branches:
            self.stdout.write(f'  - {b.name} ({b.id}) ext={b.external_id}')

        failures = 0
        rf = RequestFactory()

        def scoped_request(user, branch_header=None, claims=None):
            req = rf.get('/auth/me/')
            req.user = user
            req.auth = claims or {}
            if branch_header:
                req.META['HTTP_X_BRANCH_ID'] = branch_header
            attach_branch_context(req)
            return req

        kochi = next((b for b in branches if 'kochi' in b.name.lower()), branches[0] if branches else None)
        bangalore = next((b for b in branches if 'bang' in b.name.lower()), branches[-1] if len(branches) > 1 else None)

        admin = User.objects.filter(company=company, email__icontains='tcs@gmail').first()
        anas = User.objects.filter(company=company, email__icontains='anas@').first()
        arjun = User.objects.filter(company=company, email__icontains='arjun@').first()

        if admin and kochi and bangalore:
            admin_claims = {'access_scope': 'all', 'multiple_branches_enabled': True, 'branch_ids': []}
            req_k = scoped_request(admin, str(kochi.id), admin_claims)
            req_b = scoped_request(admin, str(bangalore.id), admin_claims)
            me = branches_payload(req_k)
            if not me.get('branch_filtering_enabled'):
                failures += 1
                self.stderr.write(self.style.ERROR('FAIL: admin branch_filtering_enabled is False'))
            elif len(me.get('branches') or []) < 2:
                failures += 1
                self.stderr.write(self.style.ERROR(f'FAIL: admin switcher has {len(me.get("branches") or [])} branches'))
            else:
                self.stdout.write(self.style.SUCCESS(f'OK: admin switcher lists {len(me["branches"])} branches'))

            kochi_pts = set(apply_branch_scope(
                ProductType.objects.filter(company=company), req_k,
            ).values_list('name', flat=True))
            bangalore_pts = set(apply_branch_scope(
                ProductType.objects.filter(company=company), req_b,
            ).values_list('name', flat=True))
            overlap = kochi_pts & bangalore_pts
            if overlap and kochi.id != bangalore.id:
                failures += 1
                self.stderr.write(self.style.ERROR(f'FAIL: product types visible in both units: {overlap}'))
            else:
                self.stdout.write(self.style.SUCCESS(
                    f'OK: admin Kochi PT={kochi_pts or "(none)"} Bangalore PT={bangalore_pts or "(none)"}'
                ))

        if anas and bangalore:
            anas_claims = {
                'access_scope': 'branch',
                'multiple_branches_enabled': True,
                'branch_ids': [str(bangalore.external_id)],
            }
            req = scoped_request(anas, claims=anas_claims)
            if len(branches_payload(req).get('branches') or []) != 1:
                failures += 1
                self.stderr.write(self.style.ERROR('FAIL: Anas should see exactly one branch in switcher'))
            kochi_pts = set(apply_branch_scope(
                ProductType.objects.filter(company=company), req,
            ).values_list('name', flat=True))
            if kochi_pts:
                failures += 1
                self.stderr.write(self.style.ERROR(f'FAIL: Anas sees Kochi data: {kochi_pts}'))
            else:
                self.stdout.write(self.style.SUCCESS('OK: Anas sees no Kochi product types'))

        if arjun and kochi:
            arjun_claims = {
                'access_scope': 'branch',
                'multiple_branches_enabled': True,
                'branch_ids': [str(kochi.external_id)],
            }
            req = scoped_request(arjun, claims=arjun_claims)
            names = set(apply_branch_scope(
                WorkflowTemplate.objects.filter(company=company), req,
            ).values_list('name', flat=True))
            kochi_wfs = set(WorkflowTemplate.objects.filter(company=company, branch=kochi).values_list('name', flat=True))
            if names != kochi_wfs and kochi_wfs:
                failures += 1
                self.stderr.write(self.style.ERROR(f'FAIL: Arjun workflows {names} != expected {kochi_wfs}'))
            else:
                self.stdout.write(self.style.SUCCESS(f'OK: Arjun workflows {names or "(none)"}'))

        if failures:
            self.stderr.write(self.style.ERROR(f'{failures} verification failure(s)'))
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS('All branch isolation checks passed.'))
