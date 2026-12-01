"""
Custom User model with RBAC for Zitr Task.
"""
import uuid
from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from zitrflow_backend.base_models import TimestampedModel


class Role(models.TextChoices):
    ADMIN = 'admin', 'Admin'
    CEO = 'ceo', 'CEO'
    MANAGER = 'manager', 'Manager / Department Head'
    COORDINATOR = 'coordinator', 'Project Coordinator'
    EMPLOYEE = 'employee', 'Employee'
    REVIEWER = 'reviewer', 'Reviewer / Approver'


# Executive / leadership roles with company-wide visibility (dashboard, revenue, audit).
MANAGER_LIKE_ROLES = (Role.ADMIN, Role.CEO, Role.MANAGER)
# Roles that can see broader task/list scopes (not assignee-only).
STAFF_SCOPE_ROLES = (Role.ADMIN, Role.CEO, Role.MANAGER, Role.COORDINATOR)
# Only these roles see every company project; others are limited to membership.
COMPANY_WIDE_PROJECT_ROLES = (Role.ADMIN,)


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError('Email is required')
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', Role.ADMIN)
        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE,
        related_name='users', null=True, blank=True
    )
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=255)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.EMPLOYEE)
    # Mirror of central User/Auth service role (source of truth for RBAC mapping)
    central_role_id = models.UUIDField(null=True, blank=True, db_index=True)
    role_slug = models.CharField(max_length=50, blank=True, default='')
    role_name = models.CharField(max_length=100, blank=True, default='')
    designation = models.ForeignKey(
        'tenancy.Designation', on_delete=models.SET_NULL, null=True, blank=True
    )
    department = models.ForeignKey(
        'tenancy.Department', on_delete=models.SET_NULL, null=True, blank=True
    )
    team = models.ForeignKey(
        'tenancy.Team', on_delete=models.SET_NULL, null=True, blank=True
    )
    avatar_url = models.CharField(max_length=500, blank=True, default='')
    phone = models.CharField(max_length=20, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    # Mirrored from User service org-unit assignments (for assignee filtering)
    org_access_scope = models.CharField(
        max_length=20, default='all',
        help_text="'all' = every unit; 'branch' = only org_unit_external_ids",
    )
    org_unit_external_ids = models.JSONField(
        default=list, blank=True,
        help_text='User-service org unit external ids this user may access',
    )
    last_login_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['full_name']

    def __str__(self):
        return f"{self.full_name} ({self.email})"

    @property
    def is_admin(self):
        return self.role == Role.ADMIN

    @property
    def is_ceo(self):
        return self.role == Role.CEO

    @property
    def is_manager(self):
        return self.role in MANAGER_LIKE_ROLES

    @property
    def can_cancel_tasks(self):
        return self.role in MANAGER_LIKE_ROLES

    @property
    def can_see_revenue(self):
        return self.role in MANAGER_LIKE_ROLES

    @property
    def can_see_audit_log(self):
        return self.role in MANAGER_LIKE_ROLES

    @property
    def initials(self):
        parts = self.full_name.split()
        return ''.join(p[0].upper() for p in parts[:2]) if parts else 'U'

    @property
    def user_code(self):
        return f"USR-{str(self.id)[:8].upper()}"


class UserPreference(TimestampedModel):
    """Per-user UI preferences (terminology + locale overrides)."""
    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name='ui_preferences',
    )
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE,
        related_name='user_ui_preferences', null=True, blank=True,
    )
    terminology = models.JSONField(default=dict, blank=True)
    # Locale overrides — blank/null means fall back to organization defaults
    timezone = models.CharField(max_length=50, blank=True, null=True, default=None)
    currency = models.CharField(max_length=10, blank=True, null=True, default=None)
    date_format = models.CharField(max_length=20, blank=True, null=True, default=None)
    language = models.CharField(max_length=10, blank=True, null=True, default=None)
    # Per-user Create Project defaults (priority, risk, …)
    project_defaults = models.JSONField(default=dict, blank=True)
    # Convenience column mirrored from project_defaults.priority (null = fall back to medium)
    default_project_priority = models.CharField(max_length=20, blank=True, null=True, default=None)
    # Per-user Create Task defaults (priority, …)
    task_defaults = models.JSONField(default=dict, blank=True)
    # Convenience column mirrored from task_defaults.priority (null = fall back to medium)
    default_task_priority = models.CharField(max_length=20, blank=True, null=True, default=None)
    # Per-user sidebar section order + item visibility
    # { "sections": [{ "id": "overview", "items": [{ "id": "dashboard", "visible": true }, ...] }, ...] }
    sidebar_layout = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f"prefs:{self.user_id}"


class UserTablePreference(TimestampedModel):
    """
    Per-user table column order + visibility.
    Scoped to (user, table_key) so preferences never leak across users.
    """
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='table_preferences'
    )
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE,
        related_name='user_table_preferences', null=True, blank=True,
    )
    table_key = models.CharField(
        max_length=64, db_index=True,
        help_text="e.g. projects, tasks, subtasks, time_logs, follow_ups",
    )
    # [{ "id": "code", "label": "Project Code", "visible": true, "locked": false }, ...]
    columns = models.JSONField(default=list, blank=True)

    class Meta:
        unique_together = ('user', 'table_key')
        ordering = ['table_key']

    def __str__(self):
        return f"{self.user_id}:{self.table_key}"


class CompanyTableModule(TimestampedModel):
    """
    Company-level table module registry (built-in overrides + custom modules).
    Lets admins register new modules/fields from the Settings UI without code changes.
    """
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE,
        related_name='table_modules',
    )
    table_key = models.CharField(max_length=64, db_index=True)
    label = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True, default='')
    # Default column definitions for this module within the company.
    columns = models.JSONField(default=list, blank=True)
    # True when this row only extends/overrides a built-in module.
    is_system_override = models.BooleanField(default=False)

    class Meta:
        unique_together = ('company', 'table_key')
        ordering = ['label', 'table_key']

    def __str__(self):
        return f"{self.company_id}:{self.table_key}"


