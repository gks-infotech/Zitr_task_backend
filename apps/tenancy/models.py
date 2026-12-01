"""
Tenancy models — Company, Branch, Department, Team, Designation
Every piece of data in Zitr Task is scoped to a company_id.
"""
from django.db import models
from zitrflow_backend.base_models import TimestampedModel


class Company(TimestampedModel):
    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True, max_length=100)
    # Link to User-service tenant (ERP integration)
    external_tenant_id = models.CharField(max_length=64, unique=True, null=True, blank=True, db_index=True)
    owner = models.ForeignKey(
        'users.User', on_delete=models.PROTECT,
        related_name='owned_companies', null=True
    )
    # White-label config
    # CharField (not URLField) so long CDN / signed URLs and blank clear still save.
    logo_url = models.CharField(max_length=1024, blank=True, default='')
    primary_color = models.CharField(max_length=7, default='#04A983')
    accent_color = models.CharField(max_length=7, default='#059669')
    # Terminology overrides (configurable per tenant)
    project_label = models.CharField(max_length=50, default='Project')
    task_label = models.CharField(max_length=50, default='Task')
    stage_label = models.CharField(max_length=50, default='Stage')
    client_label = models.CharField(max_length=50, default='Client')
    product_label = models.CharField(max_length=50, default='Product')
    department_label = models.CharField(max_length=50, default='Department')
    # Organization Settings
    currency = models.CharField(max_length=10, default='USD')
    date_format = models.CharField(max_length=20, default='YYYY-MM-DD')
    language = models.CharField(max_length=10, default='en')
    # Complex Settings JSON (Notifications, Reminders, etc.)
    preferences = models.JSONField(default=dict, blank=True)
    # Meta
    is_active = models.BooleanField(default=True)
    timezone = models.CharField(max_length=50, default='UTC')
    tagline = models.CharField(max_length=255, blank=True, default='Where Work Flows Into Process.')
    # Product feature entitlements (core + optional). Empty → treated as core-only.
    enabled_modules = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name_plural = 'Companies'

    def __str__(self):
        return self.name


class Branch(TimestampedModel):
    class UnitType(models.TextChoices):
        HEAD_OFFICE = 'head_office', 'Head Office'
        ZONAL_OFFICE = 'zonal_office', 'Zonal Office'
        BRANCH = 'branch', 'Branch'
        OTHER = 'other', 'Other'

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='branches')
    # Mirror of User-service Branch / OrganizationUnit.legacy_branch UUID
    external_id = models.UUIDField(null=True, blank=True, db_index=True)
    code = models.CharField(max_length=50, blank=True, default='')
    name = models.CharField(max_length=255)
    location = models.CharField(max_length=255, blank=True)
    parent = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='children',
    )
    unit_type = models.CharField(
        max_length=20, choices=UnitType.choices, default=UnitType.BRANCH,
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ('company', 'name')
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'external_id'],
                name='uniq_branch_company_external_id',
                condition=models.Q(external_id__isnull=False),
            ),
        ]

    def __str__(self):
        return f"{self.company.name} — {self.name}"

    def descendant_ids(self, include_self=True):
        """BFS over parent→children tree. Returns UUID list of this unit + descendants."""
        ids = []
        if include_self:
            ids.append(self.id)
        queue = list(self.children.filter(is_active=True))
        while queue:
            node = queue.pop(0)
            ids.append(node.id)
            queue.extend(list(node.children.filter(is_active=True)))
        return ids


class Department(TimestampedModel):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='departments')
    branch = models.ForeignKey(Branch, on_delete=models.SET_NULL, null=True, blank=True, related_name='departments')
    name = models.CharField(max_length=255)
    head = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='headed_departments'
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ('company', 'name')

    def __str__(self):
        return f"{self.company.name} / {self.name}"


class Team(TimestampedModel):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='teams')
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name='teams')
    name = models.CharField(max_length=255)
    lead = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='led_teams'
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ('company', 'name')

    def __str__(self):
        return self.name


class Designation(TimestampedModel):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='designations')
    name = models.CharField(max_length=255)
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True)
    level = models.PositiveIntegerField(default=1)  # hierarchy level
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ('company', 'name')

    def __str__(self):
        return self.name

