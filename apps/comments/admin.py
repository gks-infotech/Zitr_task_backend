from django.contrib import admin
from .models import Comment


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'company', 'author', 'project', 'is_edited', 'is_deleted', 'created_at')
    list_filter = ('company', 'is_deleted', 'is_edited')
    search_fields = ('body', 'author__full_name', 'author__email')
    readonly_fields = ('is_edited', 'edited_at', 'created_at', 'updated_at')
    filter_horizontal = ('mentions',)
    ordering = ('-created_at',)
