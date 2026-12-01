from django.urls import path
from .views import *

urlpatterns = [
    path('v1/comments-list/', CommentListAPIView.as_view(), name='comments-list'),
    path('v1/comments-retrieve-update-destroy/<str:pk>/', CommentDetailAPIView.as_view(), name='comments-detail'),
    path('v1/comment-projects-summary/', CommentProjectsSummaryAPIView.as_view(), name='comment-projects-summary'),
]
