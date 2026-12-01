"""
RBAC permission classes for Zitr Task.
Effective codes come from Zitrflow RolePermission (resolved via JWT role_id / role_slug).
Local Team Role remains a legacy fallback when the RBAC matrix is empty for non-admins.
"""
from rest_framework.permissions import BasePermission, SAFE_METHODS
from apps.users.models import Role


def get_erp_permission_codes(request):
    """
    Effective Zitrflow permission codes for this request.
    Resolved from RolePermission (cached); not from JWT permission_codes.
    """
    from apps.rbac.services import resolve_effective_permissions
    return resolve_effective_permissions(request)


def has_fine_grained_zitrflow_codes(codes):
    """True when the effective set includes zitrflow.{resource}.{action} matrix codes."""
    for code in codes or []:
        parts = str(code).split('.')
        if (
            len(parts) == 3
            and parts[0] == 'zitrflow'
            and parts[2] in ('view', 'create', 'update', 'delete')
        ):
            return True
    return False


def rbac_enforcement_active(company_id, user_id, codes) -> bool:
    """
    True when deny-by-default RBAC should apply (company matrix, user overrides,
    or effective resource-level codes present).
    """
    if codes and has_fine_grained_zitrflow_codes(codes):
        return True
    from apps.rbac.models import RolePermission, UserPermissionOverride
    if RolePermission.objects.filter(company_id=company_id).exists():
        return True
    if UserPermissionOverride.objects.filter(company_id=company_id, user_id=user_id).exists():
        return True
    return False


# Custom @action names that should map to update/delete rather than create.
_POST_ACTION_AS_UPDATE = frozenset({
    'archive', 'reopen', 'update_status', 'add_team_member', 'remove_team_member',
    'reactivate', 'reorder', 'complete', 'reopen_follow_up', 'assign',
    'toggle_completion', 'save_progress', 'complete_stage',
})
_POST_ACTION_AS_DELETE = frozenset({'cancel', 'soft_delete'})

_VIEWSET_ACTION_CODES = {
    'list': 'view',
    'retrieve': 'view',
    'create': 'create',
    'update': 'update',
    'partial_update': 'update',
    'destroy': 'delete',
}


def _erp_action_code(resource, request, view) -> str:
    action = getattr(view, 'action', None) or ''
    mapped = _VIEWSET_ACTION_CODES.get(action)
    if mapped:
        return f'zitrflow.{resource}.{mapped}'
    if request.method in SAFE_METHODS:
        return f'zitrflow.{resource}.view'
    if request.method == 'DELETE' or action in _POST_ACTION_AS_DELETE:
        return f'zitrflow.{resource}.delete'
    if request.method in ('PUT', 'PATCH') or action in _POST_ACTION_AS_UPDATE:
        return f'zitrflow.{resource}.update'
    if request.method == 'POST':
        return f'zitrflow.{resource}.create'
    return f'zitrflow.{resource}.view'


def check_erp_resource_code(codes, need: str) -> bool:
    """Check effective codes against a required zitrflow.{resource}.{action} code."""
    if 'zitrflow.config' in codes:
        return True
    if need in codes:
        return True
    # Legacy aggregate: broad read access only for view actions
    if need.endswith('.view') and 'zitrflow.view' in codes:
        return True
    return False


def user_has_erp_code(request, *required_codes):
    codes = get_erp_permission_codes(request)
    return any(c in codes for c in required_codes)


def user_has_erp_resource_action(request, resource, action):
    return user_has_erp_code(request, f'zitrflow.{resource}.{action}')


class IsCompanyAdmin(BasePermission):
    """Company Admins, or users with org_users / settings write access."""
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        codes = get_erp_permission_codes(request)
        if rbac_enforcement_active(request.user.company_id, request.user.id, codes):
            return bool(
                codes & {
                    'zitrflow.org_users.create',
                    'zitrflow.org_users.update',
                    'zitrflow.org_users.delete',
                    'zitrflow.settings.update',
                    'zitrflow.settings.view',
                    'zitrflow.config',
                }
            )
        return request.user.role == Role.ADMIN


class IsManagerOrAdmin(BasePermission):
    """Managers/Admins, or users with manage / config codes."""
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        codes = get_erp_permission_codes(request)
        if rbac_enforcement_active(request.user.company_id, request.user.id, codes):
            return bool(
                codes & {
                    'zitrflow.manage',
                    'zitrflow.config',
                    'zitrflow.product_types.update',
                    'zitrflow.workflows.update',
                    'zitrflow.projects.update',
                }
            )
        return request.user.role in (Role.ADMIN, Role.MANAGER)


class ErpResourcePermission(BasePermission):
    """
    Maps HTTP method / view.action → zitrflow.{erp_resource}.{view|create|update|delete}.
    Also enforces company product-feature entitlements for optional modules.
    Set `erp_resource = 'projects'` on the view.
    Deny-by-default when RBAC matrix or individual overrides exist for the company.
    """
    message = 'You do not have permission for this Zitr Task action.'

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        resource = getattr(view, 'erp_resource', None)
        if not resource:
            return True

        # Product feature entitlement (optional modules)
        from apps.tenancy.module_catalog import resource_allowed
        company = getattr(request.user, 'company', None)
        if not resource_allowed(company, resource):
            self.message = 'This module is not enabled for your organization.'
            return False

        codes = get_erp_permission_codes(request)
        if not rbac_enforcement_active(request.user.company_id, request.user.id, codes):
            return True

        need = _erp_action_code(resource, request, view)
        return check_erp_resource_code(codes, need)


class CanCancelTask(BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        codes = get_erp_permission_codes(request)
        if rbac_enforcement_active(request.user.company_id, request.user.id, codes):
            return user_has_erp_code(
                request, 'zitrflow.tasks.delete', 'zitrflow.tasks.update'
            )
        return request.user.can_cancel_tasks


class SameTenantPermission(BasePermission):
    def has_object_permission(self, request, view, obj):
        if not request.user.is_authenticated:
            return False
        # Company row itself (no company_id FK) — allow only the caller's tenant company
        from apps.tenancy.models import Company
        if isinstance(obj, Company):
            return bool(request.user.company_id) and str(obj.pk) == str(request.user.company_id)
        if hasattr(obj, 'company_id') and getattr(obj, 'company_id', None) is not None:
            return str(obj.company_id) == str(request.user.company_id)
        if hasattr(obj, 'user_id') and getattr(obj, 'user_id', None) is not None:
            return str(obj.user_id) == str(request.user.id)
        return False


class CanViewAuditLog(BasePermission):
    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        codes = get_erp_permission_codes(request)
        if rbac_enforcement_active(request.user.company_id, request.user.id, codes):
            return 'zitrflow.activity_log.view' in codes
        return request.user.role in (Role.ADMIN, Role.MANAGER)


def require_erp_action(request, resource, action, *, role_fallback=None):
    """
    Returns True if the user may perform zitrflow.{resource}.{action}.
    Falls back to role_fallback(user) only when RBAC is not active for the company.
    """
    codes = get_erp_permission_codes(request)
    if rbac_enforcement_active(request.user.company_id, request.user.id, codes):
        return check_erp_resource_code(codes, f'zitrflow.{resource}.{action}')
    if role_fallback is None:
        return False
    return bool(role_fallback(request.user))
