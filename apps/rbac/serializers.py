from rest_framework import serializers

from .models import (
    HARDCODED_ROLE_CHOICES,
    Permission,
    RolePermission,
    RolePermissionAudit,
    UserPermissionAudit,
)


class PermissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permission
        fields = (
            'id', 'code', 'resource', 'action', 'label', 'description', 'is_active',
        )


class RolePermissionSerializer(serializers.ModelSerializer):
    permission_code = serializers.CharField(source='permission.code', read_only=True)

    class Meta:
        model = RolePermission
        fields = (
            'id', 'central_role_id', 'role_slug', 'role_name',
            'permission', 'permission_code',
        )


        extra_kwargs = {
            'role_name': {'required': True, 'allow_blank': False}
        }

    def validate_role_name(self, value: str):
        if value is None:
            raise Exception("Role_name is required.")
        role_name = value.strip()
        if not role_name:
            raise Exception("Role_name cannot be empty or blank.")

        qs = RolePermission.objects.filter(role_name__iexact=role_name)
        if hasattr(RolePermission, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This role_name already exists.")
        return role_name

class RolePermissionsUpdateSerializer(serializers.Serializer):
    permission_codes = serializers.ListField(
        child=serializers.CharField(max_length=120),
        allow_empty=True,
    )
    role_slug = serializers.CharField(max_length=50, required=False, allow_blank=True)
    role_name = serializers.CharField(max_length=100, required=False, allow_blank=True)


class RoleMappingSerializer(serializers.Serializer):
    # Keep in sync with HARDCODED_ROLE_CHOICES (includes CEO, etc.)
    hardcoded_role = serializers.ChoiceField(choices=HARDCODED_ROLE_CHOICES)
    role_slug = serializers.CharField(max_length=50, required=False, allow_blank=True)
    role_name = serializers.CharField(max_length=100, required=False, allow_blank=True)
    reseed_permissions = serializers.BooleanField(required=False, default=True)


class RolePermissionAuditSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source='actor.email', read_only=True, default=None)

    class Meta:
        model = RolePermissionAudit
        fields = (
            'id', 'central_role_id', 'role_slug', 'actor', 'actor_email',
            'added_codes', 'removed_codes', 'created_at',
        )


class UserPermissionsUpdateSerializer(serializers.Serializer):
    granted_codes = serializers.ListField(
        child=serializers.CharField(max_length=120),
        allow_empty=True,
    )
    denied_codes = serializers.ListField(
        child=serializers.CharField(max_length=120),
        allow_empty=True,
    )


class UserPermissionAuditSerializer(serializers.ModelSerializer):
    actor_email = serializers.EmailField(source='actor.email', read_only=True, default=None)
    user_email = serializers.EmailField(source='user.email', read_only=True, default=None)

    class Meta:
        model = UserPermissionAudit
        fields = (
            'id', 'user', 'user_email', 'actor', 'actor_email',
            'granted_added', 'granted_removed', 'denied_added', 'denied_removed',
            'created_at',
        )
