"""
Tenancy serializers — Company, Branch, Department, Team, Designation
"""
from rest_framework import serializers
from .models import Company, Branch, Department, Team, Designation


class CompanySerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = [
            'id', 'name', 'slug', 'logo_url', 'primary_color', 'accent_color',
            'project_label', 'task_label', 'stage_label', 'client_label',
            'product_label', 'department_label',
            'currency', 'date_format', 'language', 'preferences',
            'enabled_modules',
            'is_active', 'timezone', 'tagline', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'enabled_modules', 'created_at', 'updated_at']

        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False},
            'logo_url': {'required': False, 'allow_blank': True},
            'tagline': {'required': False, 'allow_blank': True},
            'currency': {'required': False, 'allow_blank': False},
            'date_format': {'required': False, 'allow_blank': False},
            'language': {'required': False, 'allow_blank': False},
            'timezone': {'required': False, 'allow_blank': False},
        }

    def validate_logo_url(self, value: str):
        if value is None:
            return ''
        text = str(value).strip()
        if not text:
            return ''
        if len(text) > 1024:
            raise serializers.ValidationError('Logo URL is too long.')
        lower = text.lower()
        if not (lower.startswith('http://') or lower.startswith('https://') or lower.startswith('/')):
            raise serializers.ValidationError('Logo URL must start with http://, https://, or /.')
        return text

    def validate_name(self, value: str):
        if value is None:
            raise serializers.ValidationError("Name is required.")
        name = value.strip()
        if not name:
            raise serializers.ValidationError("Name cannot be empty or blank.")

        qs = Company.objects.filter(name__iexact=name)
        if hasattr(Company, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("This name already exists.")
        return name

class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = [
            'id', 'company', 'external_id', 'code', 'name', 'location',
            'parent', 'unit_type', 'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'external_id', 'created_at', 'updated_at']


class DepartmentSerializer(serializers.ModelSerializer):
    branch_name = serializers.StringRelatedField(source='branch', read_only=True)
    head_name = serializers.StringRelatedField(source='head', read_only=True)

    class Meta:
        model = Department
        fields = [
            'id', 'company', 'branch', 'branch_name', 'name',
            'head', 'head_name', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']


        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }

    def validate_name(self, value: str):
        if value is None:
            raise Exception("Name is required.")
        name = value.strip()
        if not name:
            raise Exception("Name cannot be empty or blank.")

        qs = Department.objects.filter(name__iexact=name)
        if hasattr(Department, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This name already exists.")
        return name

class TeamSerializer(serializers.ModelSerializer):
    department_name = serializers.StringRelatedField(source='department', read_only=True)
    lead_name = serializers.StringRelatedField(source='lead', read_only=True)

    class Meta:
        model = Team
        fields = [
            'id', 'company', 'department', 'department_name', 'name',
            'lead', 'lead_name', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']


        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }

    def validate_name(self, value: str):
        if value is None:
            raise Exception("Name is required.")
        name = value.strip()
        if not name:
            raise Exception("Name cannot be empty or blank.")

        qs = Team.objects.filter(name__iexact=name)
        if hasattr(Team, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This name already exists.")
        return name

class DesignationSerializer(serializers.ModelSerializer):
    department_name = serializers.StringRelatedField(source='department', read_only=True)

    class Meta:
        model = Designation
        fields = [
            'id', 'company', 'name', 'department', 'department_name',
            'level', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']

        extra_kwargs = {
            'name': {'required': True, 'allow_blank': False}
        }

    def validate_name(self, value: str):
        if value is None:
            raise Exception("Name is required.")
        name = value.strip()
        if not name:
            raise Exception("Name cannot be empty or blank.")

        qs = Designation.objects.filter(name__iexact=name)
        if hasattr(Designation, "is_deleted"):
            qs = qs.filter(is_deleted=False)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise Exception("This name already exists.")
        return name
