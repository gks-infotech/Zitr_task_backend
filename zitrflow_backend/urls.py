"""
URL configuration for zitrflow_backend — Zitr Task SaaS
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework import permissions
from drf_yasg.views import get_schema_view
from drf_yasg import openapi

schema_view = get_schema_view(
   openapi.Info(
      title="Zitr Task API",
      default_version='v1',
      description="API documentation for Zitr Task Multi-Tenant SaaS Platform",
      contact=openapi.Contact(email="admin@zitrflow.com"),
   ),
   public=True,
   permission_classes=(permissions.AllowAny,),
)
from apps.tenancy.internal_views import (
    ProvisionCompanyView,
    SyncCompanyModulesView,
    SyncProvisionUserView,
    SyncUserStatusView,
    DeleteCompanyView,
    CrmCreateProjectView,
    CrmConvertOptionsView,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('swagger<format>/', schema_view.without_ui(cache_timeout=0), name='schema-json'),
    path('swagger/', schema_view.with_ui('swagger', cache_timeout=0), name='schema-swagger-ui'),
    path('redoc/', schema_view.with_ui('redoc', cache_timeout=0), name='schema-redoc'),
    # Platform Admin app (public schema) — org onboarding + tenant registry
    path('api/v1/platform/', include('apps.platform_admin.urls')),
    path('api/v1/auth/', include('apps.users.urls_auth')),
    path('api/v1/internal/erp/provision-company/', ProvisionCompanyView.as_view(), name='erp-provision-company'),
    path('api/v1/internal/erp/sync-company-modules/', SyncCompanyModulesView.as_view(), name='erp-sync-company-modules'),
    path('api/v1/internal/erp/sync-user-status/', SyncUserStatusView.as_view(), name='erp-sync-user-status'),
    path('api/v1/internal/erp/sync-provision-user/', SyncProvisionUserView.as_view(), name='erp-sync-provision-user'),
    path('api/v1/internal/erp/delete-company/', DeleteCompanyView.as_view(), name='erp-delete-company'),
    path('api/v1/internal/erp/crm-create-project/', CrmCreateProjectView.as_view(), name='erp-crm-create-project'),
    path('api/v1/internal/erp/crm-convert-options/', CrmConvertOptionsView.as_view(), name='erp-crm-convert-options'),
    path('api/v1/rbac/', include('apps.rbac.urls')),
    path('api/v1/tenancy/', include('apps.tenancy.urls')),
    path('api/v1/users/', include('apps.users.urls')),
    path('api/v1/product-types/', include('apps.product_types.urls')),
    path('api/v1/projects/', include('apps.projects.urls')),
    path('api/v1/tasks/', include('apps.tasks.urls')),
    path('api/v1/personal-tasks/', include('apps.personal_tasks.urls')),
    path('api/v1/time-logs/', include('apps.time_logs.urls')),
    path('api/v1/follow-ups/', include('apps.follow_ups.urls')),
    path('api/v1/reviews/', include('apps.reviews.urls')),
    path('api/v1/comments/', include('apps.comments.urls')),
    path('api/v1/documents/', include('apps.documents.urls')),
    path('api/v1/activity-log/', include('apps.activity_log.urls')),
    path('api/v1/notifications/', include('apps.notifications.urls')),
    path('api/v1/reports/', include('apps.reports.urls')),
    path('api/v1/ai-assistant/', include('apps.ai_assistant.urls')),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
