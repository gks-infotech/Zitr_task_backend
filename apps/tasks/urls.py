from django.urls import path
from .views import *

urlpatterns = [
    path('v1/tasks-list/', TaskListAPIView.as_view(), name='tasks-list'),
    path('v1/my-work-list/', MyWorkListAPIView.as_view(), name='my-work-list'),
    path('v1/tasks-options/', TaskOptionsAPIView.as_view(), name='tasks-options'),
    path('v1/tasks-retrieve-update-destroy/<str:pk>/', TaskDetailAPIView.as_view(), name='tasks-detail'),
    path('v1/task-save-progress/<str:pk>/', TaskSaveProgressAPIView.as_view(), name='task-save-progress'),
    path('v1/task-assign-checklist/<str:pk>/', TaskAssignChecklistAPIView.as_view(), name='task-assign-checklist'),
    path('v1/task-archive/<str:pk>/', TaskArchiveAPIView.as_view(), name='task-archive'),
    path('v1/task-reactivate/<str:pk>/', TaskReactivateAPIView.as_view(), name='task-reactivate'),
    path('v1/task-bulk-upload/', TaskBulkUploadAPIView.as_view(), name='task-bulk-upload'),
    path('v1/subtasks-list/', SubtaskListAPIView.as_view(), name='subtasks-list'),
    path('v1/subtasks-options/', SubtaskOptionsAPIView.as_view(), name='subtasks-options'),
    path('v1/subtasks-retrieve-update-destroy/<str:pk>/', SubtaskDetailAPIView.as_view(), name='subtasks-detail'),
    path('v1/subtask-save-progress/<str:pk>/', SubtaskSaveProgressAPIView.as_view(), name='subtask-save-progress'),
    path('v1/subtask-archive/<str:pk>/', SubtaskArchiveAPIView.as_view(), name='subtask-archive'),
    path('v1/subtask-reactivate/<str:pk>/', SubtaskReactivateAPIView.as_view(), name='subtask-reactivate'),
    path('v1/task-checklists-list/', TaskChecklistListAPIView.as_view(), name='task-checklists-list'),
    path('v1/task-checklists-retrieve-update-destroy/<str:pk>/', TaskChecklistDetailAPIView.as_view(), name='task-checklists-detail'),
    path('v1/task-checklist-items-list/', TaskChecklistItemListAPIView.as_view(), name='task-checklist-items-list'),
    path('v1/task-checklist-items-retrieve-update-destroy/<str:pk>/', TaskChecklistItemDetailAPIView.as_view(), name='task-checklist-items-detail'),
    path('v1/task-checklist-item-toggle-completion/<str:pk>/', TaskChecklistItemToggleCompletionAPIView.as_view(), name='task-checklist-item-toggle-completion'),
    path('v1/trigger-recurring-spawn/', RecurringTaskSpawnAPIView.as_view(), name='trigger-recurring-spawn'),
]
