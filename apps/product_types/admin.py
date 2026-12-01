from django.contrib import admin
from .models import (
    ProductType, WorkflowTemplate, StageDefinition,
    PredefinedTask, StatusReason, ProductFollowUpType, ChecklistRepository,
    ChecklistTemplateItem, WorkflowStage
)


class ChecklistTemplateItemInline(admin.TabularInline):
    model = ChecklistTemplateItem
    extra = 0
    fields = ('content', 'item_type', 'is_mandatory', 'order')
    ordering = ('order',)


class WorkflowStageInline(admin.TabularInline):
    model = WorkflowStage
    extra = 0
    fields = ('stage', 'order')
    ordering = ('order',)


class PredefinedTaskInline(admin.TabularInline):
    model = PredefinedTask
    extra = 0
    fields = ('name', 'priority', 'estimated_hours', 'is_mandatory', 'reviewer')


@admin.register(ProductType)
class ProductTypeAdmin(admin.ModelAdmin):
    list_display = ('name', 'display_alias', 'company', 'work_model', 'is_active', 'created_at')
    list_filter = ('company', 'work_model', 'is_active')
    search_fields = ('name', 'display_alias')
    readonly_fields = ('created_at', 'updated_at')
    ordering = ('company', 'name')


@admin.register(WorkflowTemplate)
class WorkflowTemplateAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'company', 'industry_tag', 'version', 'is_active', 'is_default_workflow')
    list_filter = ('company', 'industry_tag', 'is_active', 'is_default_workflow')
    search_fields = ('name', 'code')
    readonly_fields = ('created_at', 'updated_at')
    inlines = [WorkflowStageInline]
    filter_horizontal = ('product_types',)


@admin.register(StageDefinition)
class StageDefinitionAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'company', 'order', 'expected_duration_days', 'invoice_trigger', 'client_approval_required', 'is_active')
    list_filter = ('company', 'invoice_trigger', 'client_approval_required', 'is_active')
    search_fields = ('name', 'code')
    readonly_fields = ('created_at', 'updated_at')
    ordering = ('company', 'order')
    inlines = [PredefinedTaskInline]


@admin.register(PredefinedTask)
class PredefinedTaskAdmin(admin.ModelAdmin):
    list_display = ('name', 'stage', 'company', 'priority', 'estimated_hours', 'is_mandatory')
    list_filter = ('company', 'priority', 'is_mandatory')
    search_fields = ('name', 'stage__name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(StatusReason)
class StatusReasonAdmin(admin.ModelAdmin):
    list_display = ('label', 'company', 'reason_type', 'order', 'requires_free_text', 'is_active')
    list_filter = ('company', 'reason_type', 'is_active')
    search_fields = ('label',)
    ordering = ('company', 'reason_type', 'order')


@admin.register(ProductFollowUpType)
class ProductFollowUpTypeAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'is_active', 'created_at')
    list_filter = ('company', 'is_active')
    search_fields = ('name',)
    ordering = ('company', 'name')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(ChecklistRepository)
class ChecklistRepositoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'company', 'category', 'version', 'is_active')
    list_filter = ('company', 'category', 'is_active')
    search_fields = ('name', 'code')
    readonly_fields = ('created_at', 'updated_at')
    inlines = [ChecklistTemplateItemInline]


@admin.register(ChecklistTemplateItem)
class ChecklistTemplateItemAdmin(admin.ModelAdmin):
    list_display = ('content', 'checklist', 'company', 'item_type', 'is_mandatory', 'order')
    list_filter = ('company', 'item_type', 'is_mandatory')
    search_fields = ('content', 'checklist__name')
    ordering = ('checklist', 'order')
