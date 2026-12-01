from django.contrib import admin
from .models import Task, Subtask, RecurrenceRule, TaskChecklist, TaskChecklistItem


class SubtaskInline(admin.TabularInline):
    model = Subtask
    extra = 0
    fields = ('subtask_code', 'title', 'assignee', 'status', 'priority', 'due_date', 'completion_percentage')
    readonly_fields = ('subtask_code', 'completion_percentage')
    show_change_link = True


class TaskChecklistInline(admin.TabularInline):
    model = TaskChecklist
    extra = 0
    fields = ('name', 'template', 'is_mandatory')
    show_change_link = True


class TaskChecklistItemInline(admin.TabularInline):
    model = TaskChecklistItem
    extra = 0
    fields = ('content', 'is_completed', 'completed_by', 'order')
    ordering = ('order',)


@admin.register(RecurrenceRule)
class RecurrenceRuleAdmin(admin.ModelAdmin):
    list_display = ('repeat_type', 'end_type', 'occurrence_count', 'is_paused', 'is_ended')
    list_filter = ('repeat_type', 'end_type', 'is_paused', 'is_ended')


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = (
        'task_code', 'title', 'company', 'project', 'stage_instance',
        'task_type', 'status', 'priority', 'assignee', 'reviewer',
        'due_date', 'completion_percentage', 'is_recurring'
    )
    list_filter = ('company', 'status', 'priority', 'task_type', 'is_recurring', 'is_mandatory')
    search_fields = ('task_code', 'title', 'project__code', 'assignee__full_name', 'assignee__email')
    readonly_fields = (
        'task_code', 'completion_percentage', 'total_actual_hours',
        'task_time_hours', 'revision_time_hours',
        'revision_count', 'reschedule_count',
        'completion_date', 'review_date', 'created_at', 'updated_at'
    )
    ordering = ('-created_at',)
    inlines = [SubtaskInline, TaskChecklistInline]
    fieldsets = (
        ('Identity', {
            'fields': ('company', 'task_code', 'task_type', 'title', 'description')
        }),
        ('Assignment', {
            'fields': ('project', 'stage_instance', 'assignee', 'secondary_assignee', 'reviewer', 'created_by')
        }),
        ('Schedule', {
            'fields': ('planned_start_date', 'due_date', 'actual_start_date', 'actual_end_date')
        }),
        ('Status', {
            'fields': ('status', 'priority', 'completion_percentage', 'is_mandatory')
        }),
        ('Time Tracking', {
            'classes': ('collapse',),
            'fields': ('estimated_hours', 'recommended_hours', 'total_actual_hours', 'task_time_hours', 'revision_time_hours')
        }),
        ('Status Details', {
            'classes': ('collapse',),
            'fields': (
                'on_hold_reason', 'blocked_reason', 'blocked_reason_code',
                'cancellation_reason', 'revision_notes', 'revision_count', 'completion_notes'
            )
        }),
        ('Rescheduling', {
            'classes': ('collapse',),
            'fields': ('reschedule_date', 'reschedule_comment', 'reschedule_count')
        }),
        ('Recurrence', {
            'classes': ('collapse',),
            'fields': ('is_recurring', 'recurrence_rule', 'parent_series_id', 'occurrence_number', 'occurrence_total')
        }),
        ('Audit', {
            'classes': ('collapse',),
            'fields': (
                'completed_by', 'completion_date', 'reviewed_by', 'review_date',
                'cancelled_by', 'last_updated_by', 'require_acknowledgement',
                'created_at', 'updated_at'
            )
        }),
    )


@admin.register(Subtask)
class SubtaskAdmin(admin.ModelAdmin):
    list_display = (
        'subtask_code', 'title', 'company', 'task', 'assignee',
        'status', 'priority', 'due_date', 'completion_percentage'
    )
    list_filter = ('company', 'status', 'priority', 'is_recurring')
    search_fields = ('subtask_code', 'title', 'task__title', 'assignee__full_name')
    readonly_fields = ('subtask_code', 'completion_percentage', 'total_actual_hours', 'created_at', 'updated_at')
    ordering = ('task', 'created_at')


@admin.register(TaskChecklist)
class TaskChecklistAdmin(admin.ModelAdmin):
    list_display = ('name', 'task', 'company', 'template', 'is_mandatory')
    list_filter = ('company', 'is_mandatory')
    search_fields = ('name', 'task__title')
    inlines = [TaskChecklistItemInline]


@admin.register(TaskChecklistItem)
class TaskChecklistItemAdmin(admin.ModelAdmin):
    list_display = ('content', 'task_checklist', 'company', 'is_completed', 'completed_by', 'order')
    list_filter = ('company', 'is_completed')
    search_fields = ('content', 'task_checklist__name')
    ordering = ('task_checklist', 'order')
