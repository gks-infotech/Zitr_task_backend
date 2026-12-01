from django.urls import path

from .views import (
    CompanyRolesView,
    PermissionCatalogView,
    RbacAuditListView,
    RoleMappingView,
    RolePermissionsView,
    UserPermissionsView,
    UserPermissionAuditListView,
    reseed_company_defaults,
)

urlpatterns = [
    path('permissions/', PermissionCatalogView.as_view(), name='rbac-permissions'),
    path('roles/', CompanyRolesView.as_view(), name='rbac-roles'),
    path('roles/<uuid:role_id>/permissions/', RolePermissionsView.as_view(), name='rbac-role-permissions'),
    path('roles/<uuid:role_id>/mapping/', RoleMappingView.as_view(), name='rbac-role-mapping'),
    path('users/<uuid:user_id>/permissions/', UserPermissionsView.as_view(), name='rbac-user-permissions'),
    path('users/<uuid:user_id>/permission-audits/', UserPermissionAuditListView.as_view(), name='rbac-user-permission-audits'),
    path('audits/', RbacAuditListView.as_view(), name='rbac-audits'),
    path('reseed/', reseed_company_defaults, name='rbac-reseed'),
]
