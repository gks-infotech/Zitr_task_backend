from django.contrib import admin
from .models import TimeLog


@admin.register(TimeLog)
class TimeLogAdmin(admin.ModelAdmin):
    list_display = (
        'user', 'company', 'project', 'hours_spent',
        'date_of_work', 'category', 'task_status_at_log', 'created_at'
    )
    list_filter = ('company', 'category', 'date_of_work')
    search_fields = ('user__full_name', 'user__email', 'project__code', 'project__name', 'notes')
    readonly_fields = ('created_at', 'updated_at', 'task_status_at_log')
    ordering = ('-date_of_work', '-created_at')
    date_hierarchy = 'date_of_work'
