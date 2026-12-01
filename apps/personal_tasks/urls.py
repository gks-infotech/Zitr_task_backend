from django.urls import path
from .views import *

urlpatterns = [
    path('v1/personal-tasks-list/', PersonalTaskListAPIView.as_view(), name='personal-tasks-list'),
    path('v1/personal-tasks-retrieve-update-destroy/<str:pk>/', PersonalTaskDetailAPIView.as_view(), name='personal-tasks-detail'),
]
