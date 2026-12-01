"""
Project and StageInstance models — Execution Layer
"""
from django.db import models
from django.utils import timezone
from zitrflow_backend.base_models import TimestampedModel, TenantScopedManager


class ProjectStatus(models.TextChoices):
    DRAFT = 'draft', 'Draft'
    ACTIVE = 'active', 'Active'
    IN_PROGRESS = 'in_progress', 'In Progress'
    ON_HOLD = 'on_hold', 'On Hold'
    COMPLETED = 'completed', 'Completed'
    ARCHIVED = 'archived', 'Archived'
    CANCELLED = 'cancelled', 'Cancelled'


# Single source of truth for "Active Projects" (dashboard cards + project listing).
ACTIVE_PROJECT_STATUSES = (ProjectStatus.ACTIVE, ProjectStatus.IN_PROGRESS)


class Priority(models.TextChoices):
    LOW = 'low', 'Low'
    MEDIUM = 'medium', 'Medium'
    HIGH = 'high', 'High'
    CRITICAL = 'critical', 'Critical'


# Valid status transitions: from_status -> [allowed to_statuses]
ALLOWED_STATUS_TRANSITIONS = {
    'draft':       ['active', 'cancelled'],
    'active':      ['in_progress', 'on_hold', 'completed', 'archived', 'cancelled'],
    'in_progress': ['on_hold', 'completed', 'archived', 'cancelled'],
    'on_hold':     ['active', 'in_progress', 'archived', 'cancelled'],
    'completed':   ['archived', 'in_progress', 'active'],
    'archived':    ['active', 'in_progress'],
    'cancelled':   [],
}


class Project(TimestampedModel):
    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE, related_name='projects')
    name = models.CharField(max_length=500)
    code = models.CharField(max_length=50)
    client_name = models.CharField(max_length=255)
    client_address = models.TextField(blank=True, default='')
    client_contact_person = models.CharField(max_length=255, blank=True, null=True)
    client_email = models.EmailField(max_length=254, blank=True, null=True)
    client_phone = models.CharField(max_length=50, blank=True, null=True)
    alternate_client_phone = models.CharField(max_length=50, blank=True, null=True)
    project_location = models.CharField(max_length=255, blank=True, null=True)
    tags = models.JSONField(default=list, blank=True)
    # CRM lead UUID string — set when created via Won-lead → Sprint convert (idempotent)
    crm_lead_id = models.CharField(max_length=64, blank=True, null=True, db_index=True)
    product_type = models.ForeignKey('product_types.ProductType', on_delete=models.PROTECT)
    work_model = models.CharField(max_length=20, choices=[
        ('task_based', 'Task-Based'), ('workflow_based', 'Workflow-Based')
    ])
    workflow_template = models.ForeignKey(
        'product_types.WorkflowTemplate', on_delete=models.SET_NULL, null=True, blank=True
    )
    owner = models.ForeignKey('users.User', on_delete=models.PROTECT, related_name='owned_projects')
    created_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_projects')
    team_members = models.ManyToManyField(
        'users.User', related_name='project_memberships', blank=True
    )
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    status = models.CharField(max_length=20, choices=ProjectStatus.choices, default=ProjectStatus.DRAFT)
    on_hold_reason = models.ForeignKey(
        'product_types.StatusReason', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='held_projects',
    )
    on_hold_reason_text = models.TextField(blank=True)
    cancellation_reason = models.TextField(blank=True)
    planned_start_date = models.DateField(null=True, blank=True)
    planned_end_date = models.DateField(null=True, blank=True)
    actual_start_date = models.DateField(null=True, blank=True)
    actual_end_date = models.DateField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    completion_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    description = models.TextField(blank=True)
    # Revenue fields — hidden from Employee/Coordinator at serializer level
    estimated_revenue = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    actual_revenue = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    billing_notes = models.TextField(blank=True)
    currency = models.CharField(max_length=3, default='USD')
    # Department scoping
    department = models.ForeignKey(
        'tenancy.Department', on_delete=models.SET_NULL, null=True, blank=True
    )
    # Branch scoping (nullable = company-wide / legacy)
    branch = models.ForeignKey(
        'tenancy.Branch', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='projects',
    )

    objects = TenantScopedManager()

    class Meta:
        unique_together = ('company', 'code')
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.code}] {self.name}"

    @property
    def is_archived(self):
        return self.status == ProjectStatus.ARCHIVED

    def can_transition_to(self, new_status):
        return new_status in ALLOWED_STATUS_TRANSITIONS.get(self.status, [])

    def _all_tasks_approved_complete(self):
        """
        True only when every non-cancelled/archived task is Fully Completed.
        Under Review / 100% progress alone must NOT complete the project.
        """
        from apps.tasks.models import TaskStatus
        relevant = self.tasks.exclude(status__in=[TaskStatus.CANCELLED, TaskStatus.ARCHIVED])
        if not relevant.exists():
            return False
        return not relevant.exclude(status=TaskStatus.COMPLETED).exists()

    def recalculate_progress(self):
        """Recalculate completion_percentage from stage instances or direct project tasks."""
        from django.db.models import Sum
        stages = self.stage_instances.all()
        total_stages = stages.count()
        if total_stages > 0:
            total_percentage = stages.aggregate(total=Sum('completion_percentage'))['total'] or 0
            self.completion_percentage = round((total_percentage / total_stages), 2)
        else:
            # Task-based project: calculate progress directly from project tasks
            tasks = self.tasks.all()
            total_tasks = tasks.count()
            if total_tasks > 0:
                total_task_pct = tasks.aggregate(total=Sum('completion_percentage'))['total'] or 0
                self.completion_percentage = round((total_task_pct / total_tasks), 2)
            else:
                self.completion_percentage = 0

        # Hold / cancel / archive are intentional freezes — never auto-flip status from progress.
        if self.status in (
            ProjectStatus.ON_HOLD,
            ProjectStatus.CANCELLED,
            ProjectStatus.ARCHIVED,
        ):
            self.save(update_fields=['completion_percentage'])
            return

        work_fully_done = self._all_tasks_approved_complete()

        if self.completion_percentage >= 100:
            self.completion_percentage = 100
            # Progress can hit 100% while tasks are still Under Review — only complete
            # the project once every task is approved/Completed.
            if work_fully_done:
                if self.status != ProjectStatus.COMPLETED:
                    self.status = ProjectStatus.COMPLETED
                    self.completed_at = timezone.now()
                    if not self.actual_end_date:
                        self.actual_end_date = timezone.now().date()
                    self.save(update_fields=['completion_percentage', 'status', 'completed_at', 'actual_end_date'])
                    return
            elif self.status in [ProjectStatus.COMPLETED, ProjectStatus.ACTIVE]:
                self.status = ProjectStatus.IN_PROGRESS
                self.save(update_fields=['completion_percentage', 'status'])
                return
            self.save(update_fields=['completion_percentage'])
            return
        elif self.completion_percentage > 0 and self.completion_percentage < 100:
            if self.status in [ProjectStatus.COMPLETED, ProjectStatus.ACTIVE]:
                reopen_from_completed = self.status == ProjectStatus.COMPLETED
                self.status = ProjectStatus.IN_PROGRESS
                update_fields = ['completion_percentage', 'status']
                if not self.actual_start_date:
                    self.actual_start_date = timezone.now().date()
                    update_fields.append('actual_start_date')
                if reopen_from_completed:
                    self.actual_end_date = None
                    self.completed_at = None
                    update_fields.extend(['actual_end_date', 'completed_at'])
                self.save(update_fields=list(dict.fromkeys(update_fields)))
                return
        elif self.completion_percentage == 0:
            if self.status in [ProjectStatus.COMPLETED, ProjectStatus.IN_PROGRESS]:
                reopen_from_completed = self.status == ProjectStatus.COMPLETED
                self.status = ProjectStatus.ACTIVE
                update_fields = ['completion_percentage', 'status']
                if reopen_from_completed:
                    self.actual_end_date = None
                    self.completed_at = None
                    update_fields.extend(['actual_end_date', 'completed_at'])
                self.save(update_fields=list(dict.fromkeys(update_fields)))
                return
                
        self.save(update_fields=['completion_percentage'])


class StageInstance(TimestampedModel):
    """Live stage on a specific project, instantiated from a StageDefinition blueprint."""

    class StageStatus(models.TextChoices):
        NOT_STARTED = 'not_started', 'Not Started'
        IN_PROGRESS = 'in_progress', 'In Progress'
        ON_HOLD = 'on_hold', 'On Hold'
        COMPLETED = 'completed', 'Completed'
        SKIPPED = 'skipped', 'Skipped'
        CANCELLED = 'cancelled', 'Cancelled'

    company = models.ForeignKey('tenancy.Company', on_delete=models.CASCADE)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='stage_instances')
    stage_definition = models.ForeignKey(
        'product_types.StageDefinition', on_delete=models.PROTECT, null=True
    )
    name = models.CharField(max_length=255)  # copied from definition
    order = models.PositiveIntegerField(default=0)
    description = models.TextField(blank=True)
    owner = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='owned_stages')
    planned_start_date = models.DateField(null=True, blank=True)
    planned_end_date = models.DateField(null=True, blank=True)
    actual_start_date = models.DateField(null=True, blank=True)
    actual_end_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=StageStatus.choices, default=StageStatus.NOT_STARTED)
    on_hold_reason = models.ForeignKey('product_types.StatusReason', on_delete=models.SET_NULL, null=True, blank=True)
    on_hold_reason_text = models.CharField(max_length=500, blank=True)
    cancellation_reason = models.TextField(blank=True)
    completion_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    invoice_trigger = models.BooleanField(default=False)
    invoice_status = models.CharField(max_length=50, choices=[('not_invoiced', 'Not Invoiced'), ('invoice_sent', 'Invoice Sent'), ('payment_received', 'Payment Received')], default='not_invoiced')
    client_approval_status = models.CharField(max_length=50, choices=[('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected')], blank=True, null=True)
    client_approval_date = models.DateTimeField(null=True, blank=True)
    completion_notes = models.TextField(blank=True)
    completed_by = models.ForeignKey('users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='completed_stages')
    completed_date = models.DateTimeField(null=True, blank=True)
    color = models.CharField(max_length=7, default='#3B82F6')
    deleted_predefined_tasks = models.JSONField(default=list, blank=True)

    objects = TenantScopedManager()

    class Meta:
        ordering = ['order', 'created_at']

    def __str__(self):
        return f"{self.project.code} / {self.name}"
