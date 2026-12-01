"""
Product Type, Workflow, Stage, and Status Reason models.
These are the configuration layer of Zitr Task — fully tenant-configurable.
"""
from django.db import models
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class WorkModel(models.TextChoices):
    TASK_BASED = 'task_based', 'Simple & Flexible (Task-Based)'
    WORKFLOW_BASED = 'workflow_based', 'Structured & Controlled (Workflow-Based)'


class ProductType(TimestampedModel):
    """
    Tenant-defined product categories (e.g. "Villa Design", "Website Build").
    Determines the work model (Spine A or Spine B).
    """
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='product_types')
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='product_types',
    )
    name = models.CharField(max_length=255)
    display_alias = models.CharField(max_length=50, blank=True, null=True)
    description = models.TextField(blank=True)
    work_model = models.CharField(max_length=20, choices=WorkModel.choices, default=WorkModel.TASK_BASED)
    color = models.CharField(max_length=7, default='#3B82F6')
    icon = models.CharField(max_length=50, default='briefcase')
    is_active = models.BooleanField(default=True)
    is_billable = models.BooleanField(default=False)
    default_priority = models.CharField(
        max_length=10, 
        choices=[('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')],
        blank=True, null=True
    )
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_product_types')
    last_modified_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='modified_product_types')

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'name'],
                name='uniq_producttype_company_name_legacy',
                condition=models.Q(branch__isnull=True),
            ),
            models.UniqueConstraint(
                fields=['company', 'branch', 'name'],
                name='uniq_producttype_company_branch_name',
                condition=models.Q(branch__isnull=False),
            ),
        ]

    def save(self, *args, **kwargs):
        # Preserve letter case as entered (e.g. "WF Product QA") — only trim whitespace
        if self.name:
            self.name = self.name.strip()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class WorkflowTemplate(TimestampedModel):
    """Workflow template for use in Spine B."""
    INDUSTRY_CHOICES = [
        ('Architecture', 'Architecture'),
        ('Construction', 'Construction'),
        ('Consulting', 'Consulting'),
        ('IT', 'IT'),
        ('Manufacturing', 'Manufacturing')
    ]
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='workflows')
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='workflows',
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=50, blank=True, null=True)
    description = models.TextField(blank=True)
    industry_tag = models.CharField(max_length=50, blank=True, null=True, choices=INDUSTRY_CHOICES)
    estimated_total_duration_days = models.PositiveIntegerField(null=True, blank=True)
    allow_ad_hoc_tasks = models.BooleanField(default=True)
    is_default_workflow = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_workflows')
    last_modified_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='modified_workflows')
    stages = models.ManyToManyField('StageDefinition', through='WorkflowStage', related_name='workflows', blank=True)
    product_types = models.ManyToManyField('ProductType', related_name='workflows', blank=True)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class StageDefinition(TimestampedModel):
    """Blueprint stage."""
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE)
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='stage_definitions',
    )
    name = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=0)
    code = models.CharField(max_length=50, blank=True, null=True)
    predecessor_stage = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='successor_stages')
    description = models.TextField(blank=True)
    expected_duration_days = models.PositiveIntegerField(default=0)
    linked_checklist = models.ForeignKey('ChecklistRepository', on_delete=models.SET_NULL, null=True, blank=True, related_name='linked_stages')
    invoice_trigger = models.BooleanField(default=False, help_text='Revenue milestone flag')
    invoice_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    deliverable = models.CharField(max_length=500, blank=True)
    client_approval_required = models.BooleanField(default=False)
    color = models.CharField(max_length=7, default='#3B82F6')
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_stages')
    last_modified_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='modified_stages')

    objects = TenantScopedManager()

    class Meta:
        ordering = ['order']

    def __str__(self):
        return f"{self.name} (Step {self.order})"


class PredefinedTask(TimestampedModel):
    """Predefined tasks that are automatically created when a Stage is instantiated."""
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='predefined_tasks')
    stage = models.ForeignKey(StageDefinition, on_delete=models.CASCADE, related_name='predefined_tasks')
    name = models.CharField(max_length=500)
    estimated_hours = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    priority = models.CharField(max_length=10, default='medium')  # Match Task Priority
    reviewer = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='predefined_review_tasks')
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_predefined_tasks')
    last_modified_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='modified_predefined_tasks')
    is_mandatory = models.BooleanField(default=True, help_text="Required for stage completion")

    objects = TenantScopedManager()

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class StatusReason(TimestampedModel):
    """
    Configurable per-company reason list for On Hold / Blocked statuses.
    Default list is seeded; Admin can add/edit/reorder per §14.
    """
    class ReasonType(models.TextChoices):
        ON_HOLD = 'on_hold', 'On Hold'
        BLOCKED = 'blocked', 'Blocked'
        REVISION = 'revision', 'Revision'
        RESCHEDULE = 'reschedule', 'Reschedule'
        CANCELLED = 'cancelled', 'Cancelled'

    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='status_reasons')
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='status_reasons',
    )
    reason_type = models.CharField(max_length=20, choices=ReasonType.choices)
    label = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    requires_free_text = models.BooleanField(default=False)  # "Other" options

    objects = TenantScopedManager()

    class Meta:
        ordering = ['reason_type', 'order']

    def __str__(self):
        return self.label


class ProductFollowUpType(TimestampedModel):
    """Master-data catalog of product follow-up types (name only for now)."""
    company = models.ForeignKey(
        'tenancy.Company', on_delete=models.CASCADE, related_name='product_follow_up_types',
    )
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='product_follow_up_types',
    )
    name = models.CharField(max_length=255)
    icon = models.FileField(upload_to='follow_up_types/icons/', blank=True, null=True)
    is_active = models.BooleanField(default=True)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'name'],
                name='uniq_product_follow_up_type_company_name',
            ),
        ]

    def __str__(self):
        return self.name


class ChecklistRepository(TimestampedModel):
    """
    Admin-bulk-uploaded checklist items for reviews.
    Items are stored as a JSON array of strings — Admin bulk-pastes them.
    """
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='checklists')
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='checklists',
    )
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=50, blank=True, null=True)
    description = models.TextField(blank=True)
    category = models.JSONField(default=list, blank=True, null=True)
    linked_workflow_stage = models.ForeignKey('product_types.StageDefinition', on_delete=models.SET_NULL, null=True, blank=True, related_name='linked_checklists')
    bulk_input_method = models.CharField(max_length=20, choices=[('paste', 'Paste Text'), ('upload', 'Upload File')], default='paste', blank=True, null=True)
    paste_text_area = models.TextField(blank=True, null=True)
    upload_file = models.FileField(upload_to='checklists/uploads/', blank=True, null=True)
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_checklists')
    last_modified_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='modified_checklists')

    objects = TenantScopedManager()

    def save(self, *args, **kwargs):
        if self.pk:
            self.version += 1
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class ChecklistTemplateItem(TimestampedModel):
    """
    Individual items within a Checklist Template.
    """
    ITEM_TYPE_CHOICES = [
        ('checkbox', 'Checkbox (Pass/Fail)'),
        ('text', 'Text Input'),
        ('rating', 'Rating (1-5)'),
    ]

    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE)
    checklist = models.ForeignKey(ChecklistRepository, on_delete=models.CASCADE, related_name='template_items')
    content = models.CharField(max_length=500)
    item_type = models.CharField(max_length=20, choices=ITEM_TYPE_CHOICES, default='checkbox')
    is_mandatory = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)
    
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_checklist_items')
    last_modified_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='modified_checklist_items')

    objects = TenantScopedManager()

    class Meta:
        ordering = ['order', 'created_at']

    def __str__(self):
        return self.content


class WorkflowStage(models.Model):
    """
    Through model to track ordered stages within a workflow.
    """
    workflow = models.ForeignKey(WorkflowTemplate, on_delete=models.CASCADE)
    stage = models.ForeignKey(StageDefinition, on_delete=models.CASCADE)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['order']
        unique_together = ('workflow', 'stage')
