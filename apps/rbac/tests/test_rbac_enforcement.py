"""Tests for RBAC enforcement in API permission classes."""
from django.test import TestCase, RequestFactory

from apps.tenancy.models import Company
from apps.tenancy.permissions import (
    ErpResourcePermission,
    rbac_enforcement_active,
    check_erp_resource_code,
)
from apps.rbac.models import synthetic_role_id, UserPermissionOverride, Permission
from apps.rbac.services import seed_company_rbac, set_user_permission_overrides
from apps.users.models import Role, User


class RbacEnforcementTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.company = Company.objects.create(name='Enforce Co', slug='enforce-co')
        self.admin = User.objects.create_user(
            email='admin@enforce.com',
            password='pass',
            full_name='Admin',
            company=self.company,
            role=Role.ADMIN,
            central_role_id=synthetic_role_id(self.company.id, 'admin'),
            role_slug='admin',
        )
        self.employee = User.objects.create_user(
            email='emp@enforce.com',
            password='pass',
            full_name='Employee',
            company=self.company,
            role=Role.EMPLOYEE,
            central_role_id=synthetic_role_id(self.company.id, 'employee'),
            role_slug='employee',
        )
        seed_company_rbac(self.company)

    def test_aggregate_view_code_does_not_grant_create(self):
        """zitrflow.view alone must not allow create actions when RBAC is active."""
        codes = {'zitrflow.view'}
        self.assertTrue(rbac_enforcement_active(self.company.id, self.employee.id, codes))
        self.assertFalse(check_erp_resource_code(codes, 'zitrflow.projects.create'))
        self.assertTrue(check_erp_resource_code(codes, 'zitrflow.projects.view'))

    def test_individual_override_enforces_without_settings(self):
        set_user_permission_overrides(
            company=self.company,
            user=self.employee,
            granted_codes=['zitrflow.activity_log.view'],
            denied_codes=[],
            actor=self.admin,
        )
        request = self.factory.get('/')
        request.user = self.employee
        perm = ErpResourcePermission()
        view = type('V', (), {'erp_resource': 'activity_log', 'action': 'list'})()
        self.assertTrue(perm.has_permission(request, view))

    def test_employee_cannot_create_project_when_matrix_active(self):
        request = self.factory.post('/')
        request.user = self.employee
        perm = ErpResourcePermission()
        view = type('V', (), {'erp_resource': 'projects', 'action': 'create'})()
        self.assertFalse(perm.has_permission(request, view))

    def test_create_only_does_not_allow_update_or_delete(self):
        codes = {'zitrflow.product_types.create'}
        self.assertTrue(check_erp_resource_code(codes, 'zitrflow.product_types.create'))
        self.assertFalse(check_erp_resource_code(codes, 'zitrflow.product_types.update'))
        self.assertFalse(check_erp_resource_code(codes, 'zitrflow.product_types.delete'))

    def test_manage_does_not_grant_all_actions(self):
        codes = {'zitrflow.manage'}
        self.assertFalse(check_erp_resource_code(codes, 'zitrflow.product_types.create'))
        self.assertFalse(check_erp_resource_code(codes, 'zitrflow.projects.update'))

    def test_user_override_active_even_with_empty_role_codes(self):
        set_user_permission_overrides(
            company=self.company,
            user=self.employee,
            granted_codes=['zitrflow.comments.view'],
            denied_codes=[],
            actor=self.admin,
        )
        codes = {'zitrflow.comments.view'}
        self.assertTrue(rbac_enforcement_active(self.company.id, self.employee.id, codes))
