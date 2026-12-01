"""Tests for multi-branch scoping, hierarchy expansion, and API isolation."""
import uuid
from unittest.mock import MagicMock

from django.test import TestCase, RequestFactory
from rest_framework.exceptions import PermissionDenied

from apps.tenancy.models import Company, Branch
from apps.tenancy.branch_scope import (
    apply_branch_scope,
    assert_object_branch_allowed,
    attach_branch_context,
    expand_branch_ids,
    ensure_branch_mirrors,
    map_unit_type_from_central,
)
from apps.projects.models import Project
from apps.product_types.models import ProductType
from apps.users.models import Role, User
from apps.rbac.models import synthetic_role_id


class BranchScopeUnitTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.company = Company.objects.create(
            name='Branch Co', slug='branch-co',
            preferences={'multiple_branches_enabled': True},
        )
        self.ext_a = uuid.uuid4()
        self.ext_b = uuid.uuid4()
        self.ext_ho = uuid.uuid4()
        self.ext_zonal = uuid.uuid4()

        self.ho = Branch.objects.create(
            company=self.company,
            external_id=self.ext_ho,
            name='Head Office',
            code='HO',
            unit_type=Branch.UnitType.HEAD_OFFICE,
        )
        self.zonal = Branch.objects.create(
            company=self.company,
            external_id=self.ext_zonal,
            name='Zonal North',
            code='ZN',
            unit_type=Branch.UnitType.ZONAL_OFFICE,
            parent=self.ho,
        )
        self.branch_a = Branch.objects.create(
            company=self.company,
            external_id=self.ext_a,
            name='Branch A',
            code='BA',
            unit_type=Branch.UnitType.BRANCH,
            parent=self.zonal,
        )
        self.branch_b = Branch.objects.create(
            company=self.company,
            external_id=self.ext_b,
            name='Branch B',
            code='BB',
            unit_type=Branch.UnitType.BRANCH,
            parent=self.zonal,
        )
        self.user = User.objects.create_user(
            email='branchuser@test.com',
            password='pass',
            full_name='Branch User',
            company=self.company,
            role=Role.EMPLOYEE,
            central_role_id=synthetic_role_id(self.company.id, 'employee'),
            role_slug='employee',
        )
        self.pt = ProductType.objects.create(
            company=self.company,
            name='PT',
        )

    def _request(self, branch_ids=None, default=None, access_scope='branch', header=None):
        request = self.factory.get('/')
        request.user = self.user
        token = {
            'branch_ids': [str(x) for x in (branch_ids or [])],
            'default_branch_id': str(default) if default else None,
            'access_scope': access_scope,
        }
        request.auth = token
        if header:
            request.META['HTTP_X_BRANCH_ID'] = str(header)
        request._branch_context_ready = False
        request.ensure_branch_context = lambda: attach_branch_context(request)
        return request

    def test_access_scope_all_enables_multi_branch_switching(self):
        self.company.preferences = {'multiple_branches_enabled': True}
        self.company.save(update_fields=['preferences'])
        request = self._request(branch_ids=[self.ext_a], access_scope='all')
        request.auth['multiple_branches_enabled'] = True
        request.auth['org_units'] = [
            {'external_id': str(self.ext_ho), 'name': 'Head Office', 'unit_type': 'head_office'},
            {'external_id': str(self.ext_zonal), 'name': 'Zonal North', 'unit_type': 'zonal_office',
             'parent_external_id': str(self.ext_ho)},
            {'external_id': str(self.ext_a), 'name': 'Branch A', 'unit_type': 'branch',
             'parent_external_id': str(self.ext_zonal)},
            {'external_id': str(self.ext_b), 'name': 'Branch B', 'unit_type': 'branch',
             'parent_external_id': str(self.ext_zonal)},
        ]
        attach_branch_context(request)
        self.assertTrue(request.branch_filtering_enabled)
        self.assertIsNotNone(request.active_branch_id)
        self.assertGreaterEqual(len(request.authorised_branches), 2)

    def test_branch_scope_filters_without_company_preference(self):
        """JWT access_scope=branch must isolate data even if preferences never synced."""
        self.company.preferences = {}
        self.company.save(update_fields=['preferences'])
        request = self._request(branch_ids=[self.ext_a], header=self.branch_a.id)
        request.auth['multiple_branches_enabled'] = True
        attach_branch_context(request)
        self.assertTrue(request.branch_filtering_enabled)
        self.assertEqual(request.active_branch_id, self.branch_a.id)

    def test_empty_branch_ids_disables_filtering(self):
        request = self._request(branch_ids=[], access_scope='branch')
        attach_branch_context(request)
        self.assertFalse(request.branch_filtering_enabled)

    def test_single_branch_auto_select(self):
        request = self._request(branch_ids=[self.ext_a], default=self.ext_a)
        attach_branch_context(request)
        self.assertTrue(request.branch_filtering_enabled)
        self.assertEqual(request.active_branch_id, self.branch_a.id)

    def test_unauthorised_header_raises(self):
        request = self._request(branch_ids=[self.ext_a], header=self.branch_b.id)
        with self.assertRaises(PermissionDenied):
            attach_branch_context(request)

    def test_switch_active_branch(self):
        request = self._request(
            branch_ids=[self.ext_a, self.ext_b],
            default=self.ext_a,
            header=self.branch_b.id,
        )
        attach_branch_context(request)
        self.assertEqual(request.active_branch_id, self.branch_b.id)

    def test_zonal_expansion_includes_children(self):
        ids = expand_branch_ids(self.zonal)
        self.assertIn(self.zonal.id, ids)
        self.assertIn(self.branch_a.id, ids)
        self.assertIn(self.branch_b.id, ids)
        self.assertNotIn(self.ho.id, ids)

    def test_head_office_expansion_includes_all(self):
        ids = expand_branch_ids(self.ho)
        self.assertIn(self.ho.id, ids)
        self.assertIn(self.zonal.id, ids)
        self.assertIn(self.branch_a.id, ids)
        self.assertIn(self.branch_b.id, ids)

    def test_apply_branch_scope_filters_projects(self):
        Project.objects.create(
            company=self.company,
            name='A Project',
            code='PA',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=self.branch_a,
        )
        Project.objects.create(
            company=self.company,
            name='B Project',
            code='PB',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=self.branch_b,
        )
        Project.objects.create(
            company=self.company,
            name='Legacy',
            code='PL',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=None,
        )
        request = self._request(branch_ids=[self.ext_a], header=self.branch_a.id)
        attach_branch_context(request)
        qs = apply_branch_scope(
            Project.objects.filter(company=self.company), request, strict=False,
        )
        names = set(qs.values_list('name', flat=True))
        self.assertIn('A Project', names)
        self.assertIn('Legacy', names)
        self.assertNotIn('B Project', names)

    def test_strict_scope_excludes_null_and_other_branches(self):
        Project.objects.create(
            company=self.company,
            name='A Project',
            code='PA2',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=self.branch_a,
        )
        Project.objects.create(
            company=self.company,
            name='Legacy Only',
            code='PL2',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=None,
        )
        request = self._request(branch_ids=[self.ext_a], header=self.branch_a.id)
        attach_branch_context(request)
        qs = apply_branch_scope(Project.objects.filter(company=self.company), request)
        names = set(qs.values_list('name', flat=True))
        self.assertIn('A Project', names)
        self.assertNotIn('Legacy Only', names)

    def test_object_assert_denies_other_branch(self):
        proj = Project.objects.create(
            company=self.company,
            name='Secret',
            code='PS',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=self.branch_b,
        )
        request = self._request(branch_ids=[self.ext_a], header=self.branch_a.id)
        attach_branch_context(request)
        with self.assertRaises(PermissionDenied):
            assert_object_branch_allowed(proj, request)

    def test_zonal_does_not_see_child_branch_projects(self):
        Project.objects.create(
            company=self.company,
            name='Child A',
            code='CA',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=self.branch_a,
        )
        Project.objects.create(
            company=self.company,
            name='Child B',
            code='CB',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=self.branch_b,
        )
        Project.objects.create(
            company=self.company,
            name='Zonal Only',
            code='ZO',
            client_name='C',
            product_type=self.pt,
            work_model='task_based',
            owner=self.user,
            branch=self.zonal,
        )
        request = self._request(branch_ids=[self.ext_zonal], header=self.zonal.id)
        attach_branch_context(request)
        qs = apply_branch_scope(Project.objects.filter(company=self.company), request)
        names = set(qs.values_list('name', flat=True))
        self.assertIn('Zonal Only', names)
        self.assertNotIn('Child A', names)
        self.assertNotIn('Child B', names)

    def test_ensure_mirrors_with_parent_meta(self):
        ext_p = uuid.uuid4()
        ext_c = uuid.uuid4()
        mirrors = ensure_branch_mirrors(
            self.company,
            [ext_p, ext_c],
            names={str(ext_p): 'Parent Z', str(ext_c): 'Child Z'},
            meta={
                str(ext_p): {'code': 'PZ', 'unit_type': Branch.UnitType.ZONAL_OFFICE},
                str(ext_c): {
                    'code': 'CZ',
                    'unit_type': Branch.UnitType.BRANCH,
                    'parent_external_id': str(ext_p),
                },
            },
        )
        child = Branch.objects.get(company=self.company, external_id=ext_c)
        parent = Branch.objects.get(company=self.company, external_id=ext_p)
        self.assertEqual(child.parent_id, parent.id)
        self.assertEqual(parent.unit_type, Branch.UnitType.ZONAL_OFFICE)

    def test_map_unit_type(self):
        self.assertEqual(map_unit_type_from_central('head_office', ''), Branch.UnitType.HEAD_OFFICE)
        self.assertEqual(map_unit_type_from_central('', 'Zonal Office'), Branch.UnitType.ZONAL_OFFICE)
        self.assertEqual(map_unit_type_from_central('sales_office', 'Branch'), Branch.UnitType.BRANCH)
