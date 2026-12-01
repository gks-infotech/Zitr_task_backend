"""
Tests for individual user permission overrides.
"""
from django.test import TestCase, RequestFactory
from django.contrib.auth import get_user_model

from apps.tenancy.models import Company
from apps.rbac.models import synthetic_role_id
from apps.rbac.services import (
    get_user_permission_breakdown,
    set_user_permission_overrides,
    resolve_effective_permissions,
    seed_company_rbac,
)
from apps.users.models import Role

User = get_user_model()


class UserPermissionOverrideTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Test Co', slug='test-co')
        self.admin = User.objects.create_user(
            email='admin@test.com',
            password='pass',
            full_name='Admin User',
            company=self.company,
            role=Role.ADMIN,
            central_role_id=synthetic_role_id(self.company.id, 'admin'),
            role_slug='admin',
            role_name='Admin',
        )
        self.employee = User.objects.create_user(
            email='employee@test.com',
            password='pass',
            full_name='Employee User',
            company=self.company,
            role=Role.EMPLOYEE,
            central_role_id=synthetic_role_id(self.company.id, 'employee'),
            role_slug='employee',
            role_name='Employee',
        )
        seed_company_rbac(self.company)

    def test_individual_grant_adds_permission_without_affecting_role(self):
        breakdown_before = get_user_permission_breakdown(self.employee, self.company)
        self.assertNotIn('zitrflow.org_users.create', breakdown_before['role_permission_codes'])
        self.assertNotIn('zitrflow.org_users.create', breakdown_before['effective_permission_codes'])

        set_user_permission_overrides(
            company=self.company,
            user=self.employee,
            granted_codes=['zitrflow.org_users.create'],
            denied_codes=[],
            actor=self.admin,
        )

        breakdown = get_user_permission_breakdown(self.employee, self.company)
        self.assertIn('zitrflow.org_users.create', breakdown['granted_codes'])
        self.assertIn('zitrflow.org_users.create', breakdown['effective_permission_codes'])
        self.assertNotIn('zitrflow.org_users.create', breakdown['role_permission_codes'])

        other = get_user_permission_breakdown(self.admin, self.company)
        role_perms = set(other['role_permission_codes'])
        if 'zitrflow.comments.view' in role_perms:
            self.assertIn('zitrflow.comments.view', other['effective_permission_codes'])

    def test_individual_deny_removes_role_permission_for_user_only(self):
        set_user_permission_overrides(
            company=self.company,
            user=self.employee,
            granted_codes=[],
            denied_codes=['zitrflow.projects.view'],
            actor=self.admin,
        )

        breakdown = get_user_permission_breakdown(self.employee, self.company)
        self.assertIn('zitrflow.projects.view', breakdown['role_permission_codes'])
        self.assertIn('zitrflow.projects.view', breakdown['denied_codes'])
        self.assertNotIn('zitrflow.projects.view', breakdown['effective_permission_codes'])

    def test_resolve_effective_permissions_includes_overrides(self):
        set_user_permission_overrides(
            company=self.company,
            user=self.employee,
            granted_codes=['zitrflow.comments.view'],
            denied_codes=['zitrflow.projects.view'],
            actor=self.admin,
        )

        factory = RequestFactory()
        request = factory.get('/')
        request.user = self.employee
        effective = resolve_effective_permissions(request)
        self.assertIn('zitrflow.comments.view', effective)
        self.assertNotIn('zitrflow.projects.view', effective)

    def test_cannot_grant_and_deny_same_code(self):
        with self.assertRaises(ValueError):
            set_user_permission_overrides(
                company=self.company,
                user=self.employee,
                granted_codes=['zitrflow.tasks.view'],
                denied_codes=['zitrflow.tasks.view'],
                actor=self.admin,
            )
