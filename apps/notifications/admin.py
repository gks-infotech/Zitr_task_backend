from django.contrib import admin
from .models import Notification


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        'title', 'company', 'recipient', 'notif_type',
        'is_read', 'email_sent', 'created_at'
    )
    list_filter = ('company', 'notif_type', 'is_read', 'email_sent')
    search_fields = ('title', 'body', 'recipient__full_name', 'recipient__email')
    readonly_fields = ('read_at', 'created_at', 'updated_at')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
