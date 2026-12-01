from django.urls import path
from .views import *

urlpatterns = [
    path('v1/companys-list/', CompanyListAPIView.as_view(), name='companys-list'),
    path('v1/companys-retrieve-update-destroy/<str:pk>/', CompanyDetailAPIView.as_view(), name='companys-detail'),
    path('v1/company-update-branding/<str:pk>/', CompanyUpdateBrandingAPIView.as_view(), name='company-update-branding'),
    path('v1/branchs-list/', BranchListAPIView.as_view(), name='branchs-list'),
    path('v1/branchs-retrieve-update-destroy/<str:pk>/', BranchDetailAPIView.as_view(), name='branchs-detail'),
    path('v1/departments-list/', DepartmentListAPIView.as_view(), name='departments-list'),
    path('v1/departments-retrieve-update-destroy/<str:pk>/', DepartmentDetailAPIView.as_view(), name='departments-detail'),
    path('v1/teams-list/', TeamListAPIView.as_view(), name='teams-list'),
    path('v1/teams-retrieve-update-destroy/<str:pk>/', TeamDetailAPIView.as_view(), name='teams-detail'),
    path('v1/designations-list/', DesignationListAPIView.as_view(), name='designations-list'),
    path('v1/designations-retrieve-update-destroy/<str:pk>/', DesignationDetailAPIView.as_view(), name='designations-detail'),
]
