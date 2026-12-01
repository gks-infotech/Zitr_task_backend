from django.urls import path
from .views import (
    DashboardSummaryAPIView,
    ProjectHealthReportAPIView,
    OverdueTasksReportAPIView,
    TeamWorkloadReportAPIView,
    TimeTrackingReportAPIView,
    RevenueProjectionReportAPIView,
    TaskCompletionReportAPIView,
    RescheduledTasksReportAPIView,
    StagePerformanceReportAPIView,
    EmployeeProductivityReportAPIView,
    SingleProjectSummaryReportAPIView,
    FollowUpReportAPIView,
    ReviewTurnaroundReportAPIView,
    AuditTrailReportAPIView,
)

urlpatterns = [
    # Dashboard
    path('v1/dashboard-summary/', DashboardSummaryAPIView.as_view(), name='dashboard-summary'),

    # Project Reports
    path('v1/reports/project-health/', ProjectHealthReportAPIView.as_view(), name='report-project-health'),
    path('v1/reports/revenue-projection/', RevenueProjectionReportAPIView.as_view(), name='report-revenue-projection'),
    path('v1/reports/project-summary/<uuid:project_id>/', SingleProjectSummaryReportAPIView.as_view(), name='report-single-project-summary'),

    # Task Reports
    path('v1/reports/overdue-tasks/', OverdueTasksReportAPIView.as_view(), name='report-overdue-tasks'),
    path('v1/reports/task-completion/', TaskCompletionReportAPIView.as_view(), name='report-task-completion'),
    path('v1/reports/rescheduled-tasks/', RescheduledTasksReportAPIView.as_view(), name='report-rescheduled-tasks'),

    # Time Reports
    path('v1/reports/time-tracking/', TimeTrackingReportAPIView.as_view(), name='report-time-tracking'),

    # Team & Employee Reports
    path('v1/reports/team-workload/', TeamWorkloadReportAPIView.as_view(), name='report-team-workload'),
    path('v1/reports/employee-productivity/', EmployeeProductivityReportAPIView.as_view(), name='report-employee-productivity'),

    # Stage Reports
    path('v1/reports/stage-performance/', StagePerformanceReportAPIView.as_view(), name='report-stage-performance'),

    # Quality, Follow-up & Audit Reports
    path('v1/reports/followup-summary/', FollowUpReportAPIView.as_view(), name='report-followup-summary'),
    path('v1/reports/review-turnaround/', ReviewTurnaroundReportAPIView.as_view(), name='report-review-turnaround'),
    path('v1/reports/audit-trail/', AuditTrailReportAPIView.as_view(), name='report-audit-trail'),
]
