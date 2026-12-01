"""
RBAC admin APIs — permission catalog + per-role assignment matrix.
"""
import uuid

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.tenancy.permissions import IsCompanyAdmin, user_has_erp_code

from .models import Permission, RolePermission, RolePermissionAudit, HARDCODED_ROLE_CHOICES
from .serializers import (
    PermissionSerializer,
    RolePermissionAuditSerializer,
    RolePermissionsUpdateSerializer,
    RoleMappingSerializer,
    UserPermissionsUpdateSerializer,
    UserPermissionAuditSerializer,
)
from .services import (
    list_company_roles,
    seed_company_rbac,
    set_role_permissions,
    map_central_role_to_hardcoded,
    get_hardcoded_role_for,
    get_user_permission_breakdown,
    set_user_permission_overrides,
)


def _company_or_403(request):
    company = getattr(request.user, 'company', None)
    if not company:
        return None
    return company


class CanManageRbac(IsCompanyAdmin):
    """Company admin or holder of zitrflow.settings.update."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if user_has_erp_code(request, 'zitrflow.settings.update', 'zitrflow.config'):
            return True
        return super().has_permission(request, view)


class CanViewUserPermissions(IsCompanyAdmin):
    """View individual user permission breakdown."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if user_has_erp_code(
            request,
            'zitrflow.user_permissions.view',
            'zitrflow.user_permissions.update',
            'zitrflow.config',
        ):
            return True
        return super().has_permission(request, view)


class CanManageUserPermissions(IsCompanyAdmin):
    """Modify individual user permission overrides."""

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        if user_has_erp_code(
            request,
            'zitrflow.user_permissions.update',
            'zitrflow.config',
        ):
            return True
        return super().has_permission(request, view)


class PermissionCatalogView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Permission.objects.filter(is_active=True)
        resource = request.query_params.get('resource')
        if resource:
            qs = qs.filter(resource=resource)
        else:
            # Hide optional-module resources the company is not entitled to
            company = getattr(request.user, 'company', None)
            if company is not None:
                from apps.tenancy.module_catalog import resource_allowed, RESOURCE_FEATURE_MAP
                blocked = {
                    res
                    for res in RESOURCE_FEATURE_MAP
                    if not resource_allowed(company, res)
                }
                if blocked:
                    qs = qs.exclude(resource__in=blocked)
        return Response(PermissionSerializer(qs, many=True).data)


class CompanyRolesView(APIView):
    permission_classes = [IsAuthenticated, CanManageRbac]

    def get(self, request):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)
        # Prefer seeding from User-service hierarchy levels (dynamic roles)
        from .services import fetch_central_roles
        central = []
        if company.external_tenant_id:
            central = fetch_central_roles(str(company.external_tenant_id))
        if central:
            seed_company_rbac(company, roles=central)
        else:
            seed_company_rbac(company)
        return Response(list_company_roles(company))


class RolePermissionsView(APIView):
    permission_classes = [IsAuthenticated, CanManageRbac]

    def get(self, request, role_id):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            rid = uuid.UUID(str(role_id))
        except (TypeError, ValueError):
            return Response({'detail': 'Invalid role id.'}, status=status.HTTP_400_BAD_REQUEST)

        codes = list(
            RolePermission.objects.filter(
                company=company, central_role_id=rid
            ).values_list('permission__code', flat=True)
        )
        # Drop codes for optional modules the company does not have
        from apps.tenancy.module_catalog import resource_allowed
        codes = [
            c for c in codes
            if not (
                len(str(c).split('.')) == 3
                and str(c).startswith('zitrflow.')
                and str(c).split('.')[2] in ('view', 'create', 'update', 'delete')
                and not resource_allowed(company, str(c).split('.')[1])
            )
        ]
        meta = (
            RolePermission.objects.filter(company=company, central_role_id=rid)
            .values('role_slug', 'role_name')
            .first()
        ) or {}
        hardcoded = get_hardcoded_role_for(company, rid)
        return Response({
            'central_role_id': str(rid),
            'role_slug': meta.get('role_slug', ''),
            'role_name': meta.get('role_name', ''),
            'hardcoded_role': hardcoded,
            'hardcoded_role_choices': [
                {'value': v, 'label': lab} for v, lab in HARDCODED_ROLE_CHOICES
            ],
            'permission_codes': sorted(codes),
        })

    def put(self, request, role_id):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            rid = uuid.UUID(str(role_id))
        except (TypeError, ValueError):
            return Response({'detail': 'Invalid role id.'}, status=status.HTTP_400_BAD_REQUEST)

        ser = RolePermissionsUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        # Preserve slug/name from existing rows or roles list
        existing = (
            RolePermission.objects.filter(company=company, central_role_id=rid)
            .values('role_slug', 'role_name')
            .first()
        )
        role_slug = data.get('role_slug') or (existing or {}).get('role_slug') or ''
        role_name = data.get('role_name') or (existing or {}).get('role_name') or ''
        if not role_slug:
            for role in list_company_roles(company):
                if role['id'] == str(rid):
                    role_slug = role.get('slug') or ''
                    role_name = role_name or role.get('name') or ''
                    break

        try:
            codes = list(data['permission_codes'])
            from apps.tenancy.module_catalog import resource_allowed
            filtered = []
            for code in codes:
                parts = str(code).split('.')
                if len(parts) == 3 and parts[0] == 'zitrflow' and parts[2] in (
                    'view', 'create', 'update', 'delete'
                ):
                    if not resource_allowed(company, parts[1]):
                        continue
                filtered.append(code)

            result = set_role_permissions(
                company=company,
                central_role_id=rid,
                permission_codes=filtered,
                actor=request.user,
                role_slug=role_slug,
                role_name=role_name,
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({
            'central_role_id': str(rid),
            'role_slug': role_slug,
            'role_name': role_name,
            **result,
        })


class RbacAuditListView(APIView):
    permission_classes = [IsAuthenticated, CanManageRbac]

    def get(self, request):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)
        qs = RolePermissionAudit.objects.filter(company=company).select_related('actor')[:100]
        return Response(RolePermissionAuditSerializer(qs, many=True).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated, CanManageRbac])
def reseed_company_defaults(request):
    """
    Ensure default RolePermission rows exist for roles that have none.
    Does not overwrite customized roles.
    """
    company = _company_or_403(request)
    if not company:
        return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)
    roles = list_company_roles(company)
    created = seed_company_rbac(company, roles=roles)
    return Response({'created': created, 'roles': roles})


class RoleMappingView(APIView):
    """
    Map a User-service dynamic role onto a Zitrflow hardcoded role type.
    PUT reseeds permission defaults from that type (unless reseed_permissions=false).
    """
    permission_classes = [IsAuthenticated, CanManageRbac]

    def get(self, request, role_id):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            rid = uuid.UUID(str(role_id))
        except (TypeError, ValueError):
            return Response({'detail': 'Invalid role id.'}, status=status.HTTP_400_BAD_REQUEST)
        hardcoded = get_hardcoded_role_for(company, rid)
        return Response({
            'central_role_id': str(rid),
            'hardcoded_role': hardcoded,
            'hardcoded_role_choices': [
                {'value': v, 'label': lab} for v, lab in HARDCODED_ROLE_CHOICES
            ],
        })

    def put(self, request, role_id):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            rid = uuid.UUID(str(role_id))
        except (TypeError, ValueError):
            return Response({'detail': 'Invalid role id.'}, status=status.HTTP_400_BAD_REQUEST)

        ser = RoleMappingSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        # Prefer names from roles list when not provided
        role_slug = data.get('role_slug') or ''
        role_name = data.get('role_name') or ''
        if not role_slug or not role_name:
            for role in list_company_roles(company):
                if role['id'] == str(rid):
                    role_slug = role_slug or role.get('slug') or ''
                    role_name = role_name or role.get('name') or ''
                    break

        try:
            result = map_central_role_to_hardcoded(
                company=company,
                central_role_id=rid,
                hardcoded_role=data['hardcoded_role'],
                role_slug=role_slug,
                role_name=role_name,
                actor=request.user,
                reseed_permissions=data.get('reseed_permissions', True),
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result)


class UserPermissionsView(APIView):
    """
    Individual user permission overrides (grants/denials on top of role permissions).
    """

    def get_permissions(self):
        if self.request.method == 'GET':
            return [IsAuthenticated(), CanViewUserPermissions()]
        return [IsAuthenticated(), CanManageUserPermissions()]

    def get(self, request, user_id):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)

        from apps.users.models import User
        try:
            target = User.objects.get(pk=user_id, company=company)
        except User.DoesNotExist:
            return Response({'detail': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)

        breakdown = get_user_permission_breakdown(target, company)
        breakdown['user'] = {
            'id': str(target.id),
            'email': target.email,
            'full_name': target.full_name,
            'role': target.role,
            'role_slug': target.role_slug or target.role,
            'role_name': target.role_name or '',
        }
        return Response(breakdown)

    def put(self, request, user_id):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)

        from apps.users.models import User
        try:
            target = User.objects.get(pk=user_id, company=company)
        except User.DoesNotExist:
            return Response({'detail': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)

        ser = UserPermissionsUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        try:
            result = set_user_permission_overrides(
                company=company,
                user=target,
                granted_codes=data['granted_codes'],
                denied_codes=data['denied_codes'],
                actor=request.user,
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result)


class UserPermissionAuditListView(APIView):
    permission_classes = [IsAuthenticated, CanViewUserPermissions]

    def get(self, request, user_id):
        company = _company_or_403(request)
        if not company:
            return Response({'detail': 'No company.'}, status=status.HTTP_400_BAD_REQUEST)

        from apps.users.models import User
        from .models import UserPermissionAudit
        try:
            target = User.objects.get(pk=user_id, company=company)
        except User.DoesNotExist:
            return Response({'detail': 'User not found.'}, status=status.HTTP_404_NOT_FOUND)

        qs = (
            UserPermissionAudit.objects.filter(company=company, user=target)
            .select_related('actor', 'user')[:50]
        )
        return Response(UserPermissionAuditSerializer(qs, many=True).data)
