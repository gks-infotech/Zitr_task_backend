from django.contrib import admin

from .models import (
    Permission,
    RolePermission,
    RolePermissionAudit,
    RolePermissionDefault,
    CentralRoleMapping,
    UserPermissionOverride,
    UserPermissionAudit,
)


@admin.register(Permission)
class PermissionAdmin(admin.ModelAdmin):
    list_display = ('code', 'resource', 'action', 'label', 'is_active')
    list_filter = ('resource', 'action', 'is_active')
    search_fields = ('code', 'label')


@admin.register(RolePermissionDefault)
class RolePermissionDefaultAdmin(admin.ModelAdmin):
    list_display = ('role_slug', 'permission')
    list_filter = ('role_slug',)


@admin.register(RolePermission)
class RolePermissionAdmin(admin.ModelAdmin):
    list_display = ('company', 'central_role_id', 'role_slug', 'permission')
    list_filter = ('role_slug', 'company')
    search_fields = ('central_role_id', 'role_slug', 'permission__code')


@admin.register(CentralRoleMapping)
class CentralRoleMappingAdmin(admin.ModelAdmin):
    list_display = ('company', 'role_name', 'central_role_id', 'hardcoded_role', 'updated_at')
    list_filter = ('hardcoded_role', 'company')
    search_fields = ('central_role_id', 'role_name', 'role_slug')


@admin.register(RolePermissionAudit)
class RolePermissionAuditAdmin(admin.ModelAdmin):
    list_display = ('company', 'central_role_id', 'role_slug', 'actor', 'created_at')
    readonly_fields = ('added_codes', 'removed_codes', 'created_at', 'updated_at')


@admin.register(UserPermissionOverride)
class UserPermissionOverrideAdmin(admin.ModelAdmin):
    list_display = ('company', 'user', 'permission', 'override_type', 'updated_at')
    list_filter = ('override_type', 'company')


@admin.register(UserPermissionAudit)
class UserPermissionAuditAdmin(admin.ModelAdmin):
    list_display = ('company', 'user', 'actor', 'created_at')
    readonly_fields = (
        'granted_added', 'granted_removed', 'denied_added', 'denied_removed',
        'created_at', 'updated_at',
    )
