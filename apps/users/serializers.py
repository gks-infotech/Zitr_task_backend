"""
User serializers with role-based field visibility.
Revenue/billing fields excluded from Employee/Coordinator serializer at data level.
"""
from rest_framework import serializers
from .models import User, Role


class UserSerializer(serializers.ModelSerializer):
    initials = serializers.ReadOnlyField()
    is_admin = serializers.ReadOnlyField()
    user_code = serializers.ReadOnlyField()
    department_name = serializers.CharField(source='department.name', read_only=True, allow_null=True)
    designation_name = serializers.CharField(source='designation.name', read_only=True, allow_null=True)
    team_name = serializers.CharField(source='team.name', read_only=True, allow_null=True)

    class Meta:
        model = User
        fields = [
            'id', 'user_code', 'email', 'full_name', 'role', 'central_role_id', 'role_slug', 'role_name',
            'designation', 'designation_name', 'department', 'department_name',
            'team', 'team_name', 'avatar_url', 'phone', 'is_active', 'initials', 'is_admin',
            'last_login_at', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'user_code', 'central_role_id', 'role_slug', 'role_name',
            'last_login_at', 'created_at', 'updated_at',
        ]


        extra_kwargs = {
            'role_name': {'required': True, 'allow_blank': False}
        }

    def validate_role_name(self, value: str):
        if value is None:
            raise Exception("Role_name is required.")
        role_name = value.strip()
        if not role_name:
            raise Exception("Role_name cannot be empty or blank.")

        qs = User.objects.filter(role_name__iexact=role_name)
        if hasattr(User, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This role_name already exists.")
        return role_name

class UserMinimalSerializer(serializers.ModelSerializer):
    """Compact serializer for embedding users in other resources."""
    initials = serializers.ReadOnlyField()

    class Meta:
        model = User
        fields = ['id', 'full_name', 'email', 'role', 'avatar_url', 'initials']


        extra_kwargs = {
            'role_name': {'required': True, 'allow_blank': False}
        }

    def validate_role_name(self, value: str):
        if value is None:
            raise Exception("Role_name is required.")
        role_name = value.strip()
        if not role_name:
            raise Exception("Role_name cannot be empty or blank.")

        qs = User.objects.filter(role_name__iexact=role_name)
        if hasattr(User, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This role_name already exists.")
        return role_name

class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    company_name = serializers.CharField(write_only=True, required=False)

    class Meta:
        model = User
        fields = ['email', 'full_name', 'password', 'company_name']

    def create(self, validated_data):
        import uuid

        from django.conf import settings

        from apps.rbac.models import synthetic_role_id
        from apps.tenants.services import (
            activate_client,
            ensure_company_in_schema,
            provision_tenant,
            sanitize_schema_name,
        )

        company_name = validated_data.pop('company_name', 'My Company')
        password = validated_data.pop('password')

        # Standalone register: provision a dedicated schema for this company
        schema = sanitize_schema_name(
            f"{company_name}-{str(uuid.uuid4())[:8]}".lower().replace(' ', '_'),
            fallback=getattr(settings, 'STANDALONE_SCHEMA_NAME', 'club'),
        )
        external_id = f'standalone-{uuid.uuid4()}'
        client, company, _created = provision_tenant(
            external_tenant_id=external_id,
            name=company_name,
            schema_name=schema,
            enabled_modules=[],
        )
        activate_client(client)
        company = ensure_company_in_schema(client, name=company_name)

        admin_role_id = synthetic_role_id(company.id, Role.ADMIN)
        user = User.objects.create_user(
            **validated_data,
            password=password,
            company=company,
            role=Role.ADMIN,
            central_role_id=admin_role_id,
            role_slug=Role.ADMIN,
            role_name='Admin',
        )
        company.owner = user
        company.save(update_fields=['owner', 'updated_at'])
        return user


        extra_kwargs = {
            'role_name': {'required': True, 'allow_blank': False}
        }

    def validate_role_name(self, value: str):
        if value is None:
            raise Exception("Role_name is required.")
        role_name = value.strip()
        if not role_name:
            raise Exception("Role_name cannot be empty or blank.")

        qs = User.objects.filter(role_name__iexact=role_name)
        if hasattr(User, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This role_name already exists.")
        return role_name

class InviteUserSerializer(serializers.Serializer):
    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=255)
    role = serializers.ChoiceField(choices=Role.choices)
    department = serializers.UUIDField(required=False, allow_null=True)
    team = serializers.UUIDField(required=False, allow_null=True)
    designation = serializers.UUIDField(required=False, allow_null=True)


class CreateEmployeeSerializer(serializers.Serializer):
    """Admin create-employee with explicit password (no temp password)."""
    employee_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    first_name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    last_name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8)
    confirm_password = serializers.CharField(write_only=True, min_length=8)
    role = serializers.ChoiceField(choices=Role.choices, default=Role.EMPLOYEE)

    def validate(self, attrs):
        password = attrs.get('password') or ''
        confirm = attrs.get('confirm_password') or ''
        if password != confirm:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})

        checks = {
            'length': len(password) >= 8,
            'upper': any(c.isupper() for c in password),
            'lower': any(c.islower() for c in password),
            'digit': any(c.isdigit() for c in password),
            'special': any(not c.isalnum() for c in password),
        }
        if not all(checks.values()):
            raise serializers.ValidationError({
                'password': (
                    'Password must be at least 8 characters and include uppercase, '
                    'lowercase, number, and special character.'
                )
            })

        employee_name = (attrs.get('employee_name') or '').strip()
        first_name = (attrs.get('first_name') or '').strip()
        last_name = (attrs.get('last_name') or '').strip()
        full_name = employee_name or f'{first_name} {last_name}'.strip()
        if not full_name:
            raise serializers.ValidationError({
                'first_name': 'First name and last name are required.'
            })
        attrs['full_name'] = full_name
        return attrs


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=8)


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(write_only=True, min_length=8)
    confirm_password = serializers.CharField(write_only=True, min_length=8)

    def validate(self, attrs):
        if attrs['new_password'] != attrs['confirm_password']:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        password = attrs['new_password']
        checks = {
            'length': len(password) >= 8,
            'upper': any(c.isupper() for c in password),
            'lower': any(c.islower() for c in password),
            'digit': any(c.isdigit() for c in password),
        }
        if not all(checks.values()):
            raise serializers.ValidationError({
                'new_password': (
                    'Password must be at least 8 characters and include uppercase, '
                    'lowercase, and a number.'
                ),
            })
        return attrs

