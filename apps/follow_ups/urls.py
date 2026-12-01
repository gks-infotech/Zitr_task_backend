from django.urls import path
from .views import *

urlpatterns = [
    path('v1/follow-ups-list/', FollowUpListAPIView.as_view(), name='follow-ups-list'),
    path('v1/follow-ups-options/', FollowUpOptionsAPIView.as_view(), name='follow-ups-options'),
    path('v1/follow-ups-retrieve-update-destroy/<str:pk>/', FollowUpDetailAPIView.as_view(), name='follow-ups-detail'),
    path('v1/follow-up-assign/<str:pk>/', FollowUpAssignAPIView.as_view(), name='follow-up-assign'),
    path('v1/follow-up-reassign/<str:pk>/', FollowUpReassignAPIView.as_view(), name='follow-up-reassign'),
    path('v1/follow-up-update-status/<str:pk>/', FollowUpUpdateStatusAPIView.as_view(), name='follow-up-update-status'),
    path('v1/follow-up-save-progress/<str:pk>/', FollowUpSaveProgressAPIView.as_view(), name='follow-up-save-progress'),
    path('v1/follow-up-complete/<str:pk>/', FollowUpCompleteAPIView.as_view(), name='follow-up-complete'),
    path('v1/follow-up-cancel/<str:pk>/', FollowUpCancelAPIView.as_view(), name='follow-up-cancel'),
    path('v1/follow-up-activity-history/<str:pk>/', FollowUpActivityHistoryAPIView.as_view(), name='follow-up-activity-history'),
    path('v1/follow-up-dashboard-stats/', FollowUpDashboardStatsAPIView.as_view(), name='follow-up-dashboard-stats'),
    # Admin-only: manually trigger recurring follow-up generation (useful in dev without Celery)
    path('v1/follow-up-trigger-recurring/', FollowUpTriggerRecurringAPIView.as_view(), name='follow-up-trigger-recurring'),
]
