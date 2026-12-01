from django.contrib import admin
from .models import Review, ReviewComment


class ReviewCommentInline(admin.TabularInline):
    model = ReviewComment
    extra = 0
    fields = ('author', 'body', 'created_at')
    readonly_fields = ('created_at',)


@admin.register(Review)
class ReviewAdmin(admin.ModelAdmin):
    list_display = (
        'review_code', 'company', 'task', 'subtask',
        'reviewer', 'status', 'outcome', 'quality_score',
        'round_number', 'review_requested_date', 'review_completed_date'
    )
    list_filter = ('company', 'status', 'outcome')
    search_fields = ('review_code', 'task__title', 'subtask__title', 'reviewer__full_name')
    readonly_fields = (
        'review_code', 'time_taken_minutes',
        'review_requested_date', 'review_completed_date', 'closed_date',
        'created_at', 'updated_at'
    )
    ordering = ('-created_at',)
    inlines = [ReviewCommentInline]
    fieldsets = (
        ('Identity', {
            'fields': ('company', 'review_code', 'round_number')
        }),
        ('Work Item', {
            'fields': ('task', 'subtask')
        }),
        ('People', {
            'fields': ('reviewer', 'review_requested_by', 'review_completed_by', 'closed_by')
        }),
        ('Status & Outcome', {
            'fields': ('status', 'outcome', 'quality_score')
        }),
        ('Review Content', {
            'fields': ('notes', 'rejection_reason', 'checklist', 'checklist_responses')
        }),
        ('Timestamps', {
            'classes': ('collapse',),
            'fields': (
                'review_requested_date', 'review_completed_date',
                'closed_date', 'time_taken_minutes', 'created_at', 'updated_at'
            )
        }),
    )


@admin.register(ReviewComment)
class ReviewCommentAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'company', 'review', 'author', 'created_at')
    list_filter = ('company',)
    search_fields = ('body', 'author__full_name', 'review__review_code')
    readonly_fields = ('created_at', 'updated_at')
