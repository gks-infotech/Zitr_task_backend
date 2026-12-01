from django.urls import path
from .views import *

urlpatterns = [
    path('v1/time-logs-list/', TimeLogListAPIView.as_view(), name='time-logs-list'),
    path('v1/time-logs-retrieve-update-destroy/<str:pk>/', TimeLogDetailAPIView.as_view(), name='time-logs-detail'),
    path('v1/time-log-employee-summary/', TimeLogEmployeeSummaryAPIView.as_view(), name='time-log-employee-summary'),
    path('v1/time-log-team-workload/', TimeLogTeamWorkloadAPIView.as_view(), name='time-log-team-workload'),
    path('v1/time-log-project-summary/', TimeLogProjectSummaryAPIView.as_view(), name='time-log-project-summary'),
    path('v1/time-log-project-time-overview/', TimeLogProjectTimeOverviewAPIView.as_view(), name='time-log-project-time-overview'),
]
