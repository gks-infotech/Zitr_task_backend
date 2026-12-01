from django.contrib import admin
from .models import Project, StageInstance


class StageInstanceInline(admin.TabularInline):
    model = StageInstance
    extra = 0
    fields = ('name', 'order', 'status', 'owner', 'planned_start_date', 'planned_end_date', 'completion_percentage')
    readonly_fields = ('completion_percentage',)
    ordering = ('order',)
    show_change_link = True


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = (
        'code', 'name', 'company', 'client_name', 'product_type',
        'work_model', 'status', 'priority', 'owner',
        'planned_start_date', 'planned_end_date', 'completion_percentage'
    )
    list_filter = ('company', 'status', 'priority', 'work_model', 'product_type')
    search_fields = ('code', 'name', 'client_name')
    readonly_fields = ('completion_percentage', 'completed_at', 'archived_at', 'created_at', 'updated_at')
    filter_horizontal = ('team_members',)
    ordering = ('-created_at',)
    inlines = [StageInstanceInline]
    fieldsets = (
        ('Identity', {
            'fields': ('company', 'code', 'name', 'client_name', 'description', 'department')
        }),
        ('Type & Workflow', {
            'fields': ('product_type', 'work_model', 'workflow_template')
        }),
        ('Team', {
            'fields': ('owner', 'team_members')
        }),
        ('Schedule', {
            'fields': ('planned_start_date', 'planned_end_date', 'actual_start_date', 'actual_end_date')
        }),
        ('Status', {
            'fields': ('status', 'priority', 'completion_percentage', 'completed_at', 'archived_at')
        }),
        ('Revenue', {
            'classes': ('collapse',),
            'fields': ('estimated_revenue', 'actual_revenue', 'billing_notes', 'currency')
        }),
        ('Timestamps', {
            'classes': ('collapse',),
            'fields': ('created_at', 'updated_at')
        }),
    )


@admin.register(StageInstance)
class StageInstanceAdmin(admin.ModelAdmin):
    list_display = (
        '__str__', 'company', 'project', 'stage_definition',
        'order', 'status', 'owner',
        'planned_start_date', 'planned_end_date', 'completion_percentage'
    )
    list_filter = ('company', 'status', 'invoice_trigger', 'invoice_status', 'client_approval_status')
    search_fields = ('name', 'project__code', 'project__name')
    readonly_fields = ('completion_percentage', 'completed_date', 'created_at', 'updated_at')
    ordering = ('project', 'order')
