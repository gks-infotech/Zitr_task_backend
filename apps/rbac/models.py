"""
Zitrflow RBAC models — permission catalog + per-company role mappings.
Roles themselves live in the central User/Auth service; Zitrflow stores only
which module permissions each central role_id receives.
"""
import uuid

from django.db import models

from zitrflow_backend.base_models import TimestampedModel


# Deterministic UUIDs for standalone / template roles (company_id + slug)
ROLE_ID_NAMESPACE = uuid.UUID('7c3f9e2a-4b8d-4f1c-9e6a-1d2c3b4a5f60')


def synthetic_role_id(company_id, role_slug: str) -> uuid.UUID:
    """Stable role UUID when central auth is unavailable (standalone mode)."""
    return uuid.uuid5(ROLE_ID_NAMESPACE, f'{company_id}:{role_slug}')


class Permission(TimestampedModel):
    """Predefined Zitrflow permission (seeded; codes are not tenant-editable)."""

    code = models.CharField(max_length=120, unique=True, db_index=True)
    resource = models.CharField(max_length=50, db_index=True)
    action = models.CharField(max_length=20, db_index=True)
    label = models.CharField(max_length=255)
    description = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['resource', 'action']

    def __str__(self):
        return self.code


class RolePermissionDefault(TimestampedModel):
    """Global template: role_slug → permission (copied into companies on provision)."""

    role_slug = models.CharField(max_length=50, db_index=True)
    permission = models.ForeignKey(
        Permission, on_delete=models.CASCADE, related_name='role_defaults'
    )

    class Meta:
        unique_together = ('role_slug', 'permission')
        ordering = ['role_slug', 'permission__code']

    def __str__(self):
        return f'{self.role_slug} → {self.permission.code}'


class RolePermission(TimestampedModel):
    """Company-scoped assignment of a Zitrflow permission to a central role."""

    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='role_permissions'
    )
    central_role_id = models.UUIDField(db_index=True)
    role_slug = models.CharField(max_length=50, blank=True, default='', db_index=True)
    role_name = models.CharField(max_length=100, blank=True, default='')
    permission = models.ForeignKey(
        Permission, on_delete=models.CASCADE, related_name='role_assignments'
    )

    class Meta:
        unique_together = ('company', 'central_role_id', 'permission')
        indexes = [
            models.Index(fields=['company', 'central_role_id']),
            models.Index(fields=['company', 'role_slug']),
        ]

    def __str__(self):
        return f'{self.company_id}:{self.central_role_id} → {self.permission.code}'


class RolePermissionAudit(TimestampedModel):
    """Audit trail when an admin changes a role's permission matrix."""

    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='rbac_audits'
    )
    central_role_id = models.UUIDField()
    role_slug = models.CharField(max_length=50, blank=True, default='')
    actor = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='rbac_audits'
    )
    added_codes = models.JSONField(default=list, blank=True)
    removed_codes = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['-created_at']


HARDCODED_ROLE_CHOICES = (
    ('admin', 'Admin'),
    ('ceo', 'CEO'),
    ('manager', 'Manager'),
    ('coordinator', 'Coordinator'),
    ('employee', 'Employee'),
    ('reviewer', 'Reviewer'),
)


class CentralRoleMapping(TimestampedModel):
    """
    Maps a User-service dynamic role (central_role_id) onto a Zitrflow
    hardcoded role template (admin/manager/…). Permissions are seeded from
    that template; admins may then customize RolePermission rows.
    """

    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='role_mappings'
    )
    central_role_id = models.UUIDField(db_index=True)
    role_slug = models.CharField(max_length=50, blank=True, default='')
    role_name = models.CharField(max_length=100, blank=True, default='')
    hardcoded_role = models.CharField(
        max_length=20, choices=HARDCODED_ROLE_CHOICES, db_index=True
    )

    class Meta:
        unique_together = ('company', 'central_role_id')
        indexes = [
            models.Index(fields=['company', 'hardcoded_role']),
        ]

    def __str__(self):
        return f'{self.role_name or self.central_role_id} → {self.hardcoded_role}'


class UserPermissionOverride(TimestampedModel):
    """Per-user permission grant or deny on top of role-based permissions."""

    class OverrideType(models.TextChoices):
        GRANT = 'grant', 'Grant'
        DENY = 'deny', 'Deny'

    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='user_permission_overrides'
    )
    user = models.ForeignKey(
        'users.User', on_delete=models.CASCADE, related_name='permission_overrides'
    )
    permission = models.ForeignKey(
        Permission, on_delete=models.CASCADE, related_name='user_overrides'
    )
    override_type = models.CharField(
        max_length=10, choices=OverrideType.choices, db_index=True
    )

    class Meta:
        unique_together = ('company', 'user', 'permission')
        indexes = [
            models.Index(fields=['company', 'user']),
        ]

    def __str__(self):
        return f'{self.user_id} {self.override_type} {self.permission.code}'


class UserPermissionAudit(TimestampedModel):
    """Audit trail when an admin changes individual user permission overrides."""

    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='user_permission_audits'
    )
    user = models.ForeignKey(
        'users.User', on_delete=models.CASCADE, related_name='permission_override_audits'
    )
    actor = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='user_permission_audits_acted',
    )
    granted_added = models.JSONField(default=list, blank=True)
    granted_removed = models.JSONField(default=list, blank=True)
    denied_added = models.JSONField(default=list, blank=True)
    denied_removed = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['-created_at']
