from django.contrib import admin
from .models import FollowUp


@admin.register(FollowUp)
class FollowUpAdmin(admin.ModelAdmin):
    list_display = (
        'follow_up_code', 'title', 'company', 'assignee', 'created_by',
        'status', 'priority', 'due_date', 'overdue_flag', 'is_auto_triggered'
    )
    list_filter = ('company', 'status', 'priority', 'overdue_flag', 'is_auto_triggered', 'linked_object_type')
    search_fields = ('follow_up_code', 'title', 'assignee__full_name', 'assignee__email')
    readonly_fields = (
        'follow_up_code', 'overdue_flag',
        'reschedule_count', 'reschedule_history',
        'completed_date', 'created_at', 'updated_at'
    )
    ordering = ('due_date', 'priority')
    fieldsets = (
        ('Identity', {
            'fields': ('company', 'follow_up_code', 'title', 'description', 'follow_up_type')
        }),
        ('Link', {
            'fields': ('linked_object_type', 'content_type', 'object_id')
        }),
        ('Assignment', {
            'fields': ('assignee', 'created_by', 'last_modified_by')
        }),
        ('Schedule', {
            'fields': ('priority', 'due_date', 'due_time', 'reminder')
        }),
        ('Status', {
            'fields': ('status', 'overdue_flag', 'is_auto_triggered')
        }),
        ('Reschedule', {
            'classes': ('collapse',),
            'fields': ('reschedule_count', 'rescheduled_date', 'reschedule_comment', 'reschedule_history')
        }),
        ('Completion', {
            'classes': ('collapse',),
            'fields': ('completion_notes', 'completed_by', 'completed_date', 'cancellation_reason')
        }),
        ('Timestamps', {
            'classes': ('collapse',),
            'fields': ('created_at', 'updated_at')
        }),
    )
