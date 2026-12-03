"""Tests for branch-scoped user listing."""
import uuid
from django.test import TestCase, RequestFactory

from apps.tenancy.models import Company, Branch
from apps.tenancy.branch_scope import attach_branch_context
from apps.users.models import User, Role
from apps.users.user_access_sync import users_for_active_branch


class UserBranchFilterTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(
            name='UCo', slug='uco',
            preferences={'multiple_branches_enabled': True},
        )
        self.ext_a = uuid.uuid4()
        self.ext_b = uuid.uuid4()
        self.branch_a = Branch.objects.create(
            company=self.company, name='Edappally', code='BR4',
            external_id=self.ext_a, unit_type=Branch.UnitType.BRANCH,
        )
        self.branch_b = Branch.objects.create(
            company=self.company, name='Vytilla', code='BR3',
            external_id=self.ext_b, unit_type=Branch.UnitType.BRANCH,
        )
        self.admin = User.objects.create_user(
            email='admin@uco.test', password='x', full_name='Admin',
            company=self.company, role=Role.ADMIN,
            org_access_scope='all', org_unit_external_ids=[],
        )
        self.user_a = User.objects.create_user(
            email='a@uco.test', password='x', full_name='Anas',
            company=self.company, role=Role.EMPLOYEE,
            org_access_scope='branch',
            org_unit_external_ids=[str(self.ext_a)],
        )
        self.user_b = User.objects.create_user(
            email='b@uco.test', password='x', full_name='Arjun',
            company=self.company, role=Role.EMPLOYEE,
            org_access_scope='branch',
            org_unit_external_ids=[str(self.ext_b)],
        )
        self.factory = RequestFactory()

    def _request(self, header=None):
        request = self.factory.get('/')
        request.user = self.admin
        request.auth = {
            'branch_ids': [str(self.ext_a), str(self.ext_b)],
            'default_branch_id': str(self.ext_a),
            'access_scope': 'all',
            'multiple_branches_enabled': True,
            'org_units': [
                {'external_id': str(self.ext_a), 'name': 'Edappally', 'unit_type': 'branch'},
                {'external_id': str(self.ext_b), 'name': 'Vytilla', 'unit_type': 'branch'},
            ],
        }
        if header:
            request.META['HTTP_X_BRANCH_ID'] = str(header)
        attach_branch_context(request)
        return request

    def test_admin_sees_full_roster_on_any_branch(self):
        """Admins must see users they create even when another unit is active."""
        request = self._request(header=self.branch_a.id)
        qs = users_for_active_branch(User.objects.filter(company=self.company), request)
        emails = set(qs.values_list('email', flat=True))
        self.assertIn('a@uco.test', emails)
        self.assertIn('b@uco.test', emails)
        self.assertIn('admin@uco.test', emails)

    def test_employee_edappally_lists_only_anas_and_admin(self):
        request = self._request(header=self.branch_a.id)
        request.user = self.user_a
        qs = users_for_active_branch(User.objects.filter(company=self.company), request)
        emails = set(qs.values_list('email', flat=True))
        self.assertIn('a@uco.test', emails)
        self.assertIn('admin@uco.test', emails)
        self.assertNotIn('b@uco.test', emails)

    def test_employee_vytilla_lists_only_arjun_and_admin(self):
        request = self._request(header=self.branch_b.id)
        request.user = self.user_b
        qs = users_for_active_branch(User.objects.filter(company=self.company), request)
        emails = set(qs.values_list('email', flat=True))
        self.assertIn('b@uco.test', emails)
        self.assertIn('admin@uco.test', emails)
        self.assertNotIn('a@uco.test', emails)
