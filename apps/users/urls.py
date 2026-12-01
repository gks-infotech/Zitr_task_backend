from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import UserViewSet
from .table_preference_views import (
    UserTablePreferenceListAPIView,
    UserTablePreferenceDetailAPIView,
)
from .preference_views import (
    UserPreferencesBootstrapAPIView,
    UserLocalePreferenceAPIView,
    UserProjectDefaultsPreferenceAPIView,
    UserTaskDefaultsPreferenceAPIView,
    UserSidebarLayoutPreferenceAPIView,
    UserTerminologyPreferenceAPIView,
)
from .table_registry_views import (
    TableModuleRegistryListAPIView,
    TableModuleRegistryDetailAPIView,
)

router = DefaultRouter()
router.register('', UserViewSet, basename='user')

urlpatterns = [
    path(
        'v1/table-module-registry/',
        TableModuleRegistryListAPIView.as_view(),
        name='table-module-registry-list',
    ),
    path(
        'v1/table-module-registry/<str:table_key>/',
        TableModuleRegistryDetailAPIView.as_view(),
        name='table-module-registry-detail',
    ),
    path(
        'v1/table-preferences/',
        UserTablePreferenceListAPIView.as_view(),
        name='user-table-preferences-list',
    ),
    path(
        'v1/table-preferences/<str:table_key>/',
        UserTablePreferenceDetailAPIView.as_view(),
        name='user-table-preferences-detail',
    ),
    path(
        'v1/preferences/',
        UserPreferencesBootstrapAPIView.as_view(),
        name='user-preferences-bootstrap',
    ),
    path(
        'v1/preferences/terminology/',
        UserTerminologyPreferenceAPIView.as_view(),
        name='user-preferences-terminology',
    ),
    path(
        'v1/preferences/locale/',
        UserLocalePreferenceAPIView.as_view(),
        name='user-preferences-locale',
    ),
    # Alias without nested "v1" (some gateways rewrite /api/v1/users/preferences/...)
    path(
        'preferences/locale/',
        UserLocalePreferenceAPIView.as_view(),
        name='user-preferences-locale-alias',
    ),
    path(
        'v1/preferences/project-defaults/',
        UserProjectDefaultsPreferenceAPIView.as_view(),
        name='user-preferences-project-defaults',
    ),
    path(
        'v1/preferences/task-defaults/',
        UserTaskDefaultsPreferenceAPIView.as_view(),
        name='user-preferences-task-defaults',
    ),
    path(
        'v1/preferences/sidebar-layout/',
        UserSidebarLayoutPreferenceAPIView.as_view(),
        name='user-preferences-sidebar-layout',
    ),
    path('', include(router.urls)),
]
