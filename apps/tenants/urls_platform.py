from django.urls import path

from apps.tenants.platform_views import (
    OnboardingCompleteView,
    OnboardingValidateView,
    PlatformAuditListView,
    PlatformCreateOnboardingLinkView,
    PlatformHealthTenantsView,
    PlatformLoginView,
    PlatformMeView,
    PlatformPasswordResetConfirmView,
    PlatformPasswordResetRequestView,
    PlatformTenantDetailView,
    PlatformTenantListView,
    SubdomainAvailabilityView,
)

urlpatterns = [
    path('auth/login/', PlatformLoginView.as_view(), name='platform-login'),
    path('auth/password-reset/', PlatformPasswordResetRequestView.as_view(), name='platform-password-reset'),
    path(
        'auth/password-reset/confirm/',
        PlatformPasswordResetConfirmView.as_view(),
        name='platform-password-reset-confirm',
    ),
    path('auth/me/', PlatformMeView.as_view(), name='platform-me'),
    path('tenants/', PlatformTenantListView.as_view(), name='platform-tenants'),
    path('tenants/<str:schema_name>/', PlatformTenantDetailView.as_view(), name='platform-tenant-detail'),
    path('audit/', PlatformAuditListView.as_view(), name='platform-audit'),
    path('onboarding-links/', PlatformCreateOnboardingLinkView.as_view(), name='platform-onboarding-links'),
    path('health/tenants/', PlatformHealthTenantsView.as_view(), name='platform-health-tenants'),
    # Public onboarding (payment link landing)
    path('onboard/validate/', OnboardingValidateView.as_view(), name='onboard-validate'),
    path('onboard/complete/', OnboardingCompleteView.as_view(), name='onboard-complete'),
    path('onboard/subdomain-available/', SubdomainAvailabilityView.as_view(), name='onboard-subdomain'),
]
