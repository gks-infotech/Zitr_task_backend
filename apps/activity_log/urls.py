from django.urls import path
from .views import AuditEntryListAPIView, AuditEntryDetailAPIView

urlpatterns = [
    path('v1/activity-logs-list/', AuditEntryListAPIView.as_view(), name='activity-log-list'),
    path('v1/activity-logs-retrieve/<str:pk>/', AuditEntryDetailAPIView.as_view(), name='activity-log-detail'),
]
