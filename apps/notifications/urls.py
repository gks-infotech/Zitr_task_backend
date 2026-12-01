from django.urls import path
from .views import *

urlpatterns = [
    path('v1/notifications-list/', NotificationListAPIView.as_view(), name='notifications-list'),
    path('v1/notifications-retrieve-update-destroy/<str:pk>/', NotificationDetailAPIView.as_view(), name='notifications-detail'),
    path('v1/notification-mark-all-read/', NotificationMarkAllReadAPIView.as_view(), name='notification-mark-all-read'),
    path('v1/notification-mark-read/<str:pk>/', NotificationMarkReadAPIView.as_view(), name='notification-mark-read'),
]
