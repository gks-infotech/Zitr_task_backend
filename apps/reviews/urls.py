from django.urls import path
from .views import *

urlpatterns = [
    path('v1/reviews-list/', ReviewListAPIView.as_view(), name='reviews-list'),
    path('v1/reviews-options/', ReviewOptionsAPIView.as_view(), name='reviews-options'),
    path('v1/reviews-retrieve-update-destroy/<str:pk>/', ReviewDetailAPIView.as_view(), name='reviews-detail'),
    path('v1/review-assign/<str:pk>/', ReviewAssignAPIView.as_view(), name='review-assign'),
    path('v1/review-reassign/<str:pk>/', ReviewReassignAPIView.as_view(), name='review-reassign'),
    path('v1/review-approve/<str:pk>/', ReviewApproveAPIView.as_view(), name='review-approve'),
    path('v1/review-reject/<str:pk>/', ReviewRejectAPIView.as_view(), name='review-reject'),
    path('v1/review-checklist/<str:pk>/', ReviewChecklistAPIView.as_view(), name='review-checklist'),
    path('v1/review-resubmit/<str:pk>/', ReviewResubmitAPIView.as_view(), name='review-resubmit'),
    path('v1/review-close/<str:pk>/', ReviewCloseAPIView.as_view(), name='review-close'),
    path('v1/review-add-comment/<str:pk>/', ReviewAddCommentAPIView.as_view(), name='review-add-comment'),
    path('v1/review-comments/<str:pk>/', ReviewCommentsAPIView.as_view(), name='review-comments'),
    path('v1/review-activity-history/<str:pk>/', ReviewActivityHistoryAPIView.as_view(), name='review-activity-history'),
    path('v1/review-revision-stats/<str:pk>/', ReviewRevisionStatsAPIView.as_view(), name='review-revision-stats'),
    path('v1/review-dashboard-stats/', ReviewDashboardStatsAPIView.as_view(), name='review-dashboard-stats'),
    path('v1/review-my-reviews/', ReviewMyReviewsAPIView.as_view(), name='review-my-reviews'),
    path('v1/review-pending-reviews/', ReviewPendingReviewsAPIView.as_view(), name='review-pending-reviews'),
    path('v1/review-quality-stats/', ReviewQualityStatsAPIView.as_view(), name='review-quality-stats'),
]
