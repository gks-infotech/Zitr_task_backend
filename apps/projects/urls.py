from django.urls import path
from .views import *

urlpatterns = [
    path('v1/projects-list/', ProjectListAPIView.as_view(), name='projects-list'),
    path('v1/projects-options/', ProjectOptionsAPIView.as_view(), name='projects-options'),
    path('v1/projects-retrieve-update-destroy/<str:pk>/', ProjectDetailAPIView.as_view(), name='projects-detail'),
    path('v1/project-archive/<str:pk>/', ProjectArchiveAPIView.as_view(), name='project-archive'),
    path('v1/project-reopen/<str:pk>/', ProjectReopenAPIView.as_view(), name='project-reopen'),
    path('v1/project-update-status/<str:pk>/', ProjectUpdateStatusAPIView.as_view(), name='project-update-status'),
    path('v1/project-team-members/<str:pk>/', ProjectTeamMembersAPIView.as_view(), name='project-team-members'),
    path('v1/project-add-team-member/<str:pk>/', ProjectAddTeamMemberAPIView.as_view(), name='project-add-team-member'),
    path('v1/project-remove-team-member/<str:pk>/', ProjectRemoveTeamMemberAPIView.as_view(), name='project-remove-team-member'),
    path('v1/project-bulk-upload/', ProjectBulkUploadAPIView.as_view(), name='project-bulk-upload'),
    path('v1/project-activity-history/<str:pk>/', ProjectActivityHistoryAPIView.as_view(), name='project-activity-history'),
    path('v1/stage-instances-list/', StageInstanceListAPIView.as_view(), name='stage-instances-list'),
    path('v1/stage-instances-options/', StageInstanceOptionsAPIView.as_view(), name='stage-instances-options'),
    path('v1/stage-instances-retrieve-update-destroy/<str:pk>/', StageInstanceDetailAPIView.as_view(), name='stage-instances-detail'),
    path('v1/stage-instance-complete-stage/<str:pk>/', StageInstanceCompleteStageAPIView.as_view(), name='stage-instance-complete-stage'),
    path('v1/stage-instance-activity-history/<str:pk>/', StageInstanceActivityHistoryAPIView.as_view(), name='stage-instance-activity-history'),
]
