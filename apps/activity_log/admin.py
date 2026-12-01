from django.contrib import admin
from .models import AuditEntry


@admin.register(AuditEntry)
class AuditEntryAdmin(admin.ModelAdmin):
    list_display = (
        'actor', 'company', 'action', 'object_type',
        'object_repr', 'ip_address', 'created_at'
    )
    list_filter = ('company', 'action', 'object_type')
    search_fields = ('actor__full_name', 'actor__email', 'object_repr', 'action')
    readonly_fields = ('company', 'actor', 'action', 'object_type', 'object_id', 'object_repr',
                       'before_value', 'after_value', 'metadata', 'ip_address', 'created_at', 'updated_at')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
