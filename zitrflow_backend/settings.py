"""
Django settings for Zitr Task — Multi-Tenant SaaS Platform
"""
import os
from pathlib import Path
from datetime import timedelta
import environ

env = environ.Env(DEBUG=(bool, True))

BASE_DIR = Path(__file__).resolve().parent.parent

# Read .env file
environ.Env.read_env(os.path.join(BASE_DIR, '.env'))

SECRET_KEY = env('SECRET_KEY', default='django-insecure-dev-key-change-in-production')
DEBUG = env('DEBUG', default=True)
ALLOWED_HOSTS = ['*']
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin-allow-popups'

# ---------------------------------------------------------------------------
# Unified multi-tenant app (single project — no separate SSO portal required)
#
# - public schema: PlatformAdmin, Client/Domain, OnboardingToken
# - company schemas: users + Zitr Task product data (resolved by subdomain)
#
# ERP_AUTH_MODE=standalone (default): company users log in via /api/v1/auth/
# Legacy ERP_AUTH_MODE=integrated remains available but is optional/legacy.
# ---------------------------------------------------------------------------
ERP_AUTH_MODE = env('ERP_AUTH_MODE', default='standalone')  # standalone | integrated
ERP_INTEGRATED = ERP_AUTH_MODE == 'integrated'
ALLOW_STANDALONE_LOGIN = env.bool(
    'ALLOW_STANDALONE_LOGIN',
    default=True,
)
SSO_ENFORCE_ONLY = env.bool('SSO_ENFORCE_ONLY', default=False)
ERP_INTERNAL_KEY = env('ERP_INTERNAL_KEY', default=SECRET_KEY)
# Optional legacy central User service (leave empty for unified single-app mode)
CENTRAL_AUTH_URL = env('CENTRAL_AUTH_URL', default='')
CENTRAL_AUTH_INTERNAL_URL = env('CENTRAL_AUTH_INTERNAL_URL', default='')
CENTRAL_AUTH_INTERNAL_HOST = env('CENTRAL_AUTH_INTERNAL_HOST', default='')
ROLE_PERMISSION_CACHE_TTL = env.int('ROLE_PERMISSION_CACHE_TTL', default=60)
# Apex domain for subdomain mapping (acme.<PUBLIC_TENANT_DOMAIN>)
PUBLIC_TENANT_DOMAIN = env('PUBLIC_TENANT_DOMAIN', default='localhost')
ONBOARDING_TOKEN_EXPIRY_DAYS = env.int('ONBOARDING_TOKEN_EXPIRY_DAYS', default=14)
# Local/dev fallback schema when Host has no Domain match
STANDALONE_SCHEMA_NAME = env('STANDALONE_SCHEMA_NAME', default='club')
STANDALONE_SCHEMA_FALLBACK = env.bool('STANDALONE_SCHEMA_FALLBACK', default=True)
SCHEMA_TENANCY_ENABLED = True

# ---------------------------------------------------------------------------
# django-tenants — public registry vs per-company schemas
# Single Zitr Task DB — public registry + per-company schemas (no separate SSO portal).
#
# CRITICAL (clean DB / production migrate):
# AUTH_USER_MODEL is apps.users.User and lives ONLY in tenant schemas.
# Do NOT put django.contrib.auth, django.contrib.admin, or
# rest_framework_simplejwt.token_blacklist in SHARED_APPS — their migrations
# create FKs to users_user and fail on public with:
#   ProgrammingError: relation "users_user" does not exist
# ---------------------------------------------------------------------------
SHARED_APPS = [
    'django_tenants',
    'apps.tenants',  # Client, Domain, PlatformAdmin, OnboardingToken (public only)
    'apps.platform_admin',  # Platform Admin entry app (cleanup + URL surface)
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Libraries without User FKs in public schema
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
    'django_filters',
    'drf_yasg',
]

TENANT_APPS = [
    'django.contrib.contenttypes',
    # auth / admin / blacklist MUST be tenant-only (depend on users.User)
    'django.contrib.auth',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.admin',
    'rest_framework_simplejwt.token_blacklist',
    # Company profile + org units + all product data live in the company schema
    'apps.tenancy',
    'apps.users',
    'apps.rbac',
    'apps.product_types',
    'apps.projects',
    'apps.tasks',
    'apps.personal_tasks',
    'apps.time_logs',
    'apps.follow_ups',
    'apps.reviews',
    'apps.comments',
    'apps.activity_log',
    'apps.notifications',
    'apps.reports',
    'apps.documents',
    'apps.ai_assistant',
]

INSTALLED_APPS = list(SHARED_APPS) + [
    app for app in TENANT_APPS if app not in SHARED_APPS
]

try:
    import django_celery_beat  # noqa: F401
    # Beat schedules are global → public schema only (never TENANT_APPS)
    if 'django_celery_beat' not in SHARED_APPS:
        SHARED_APPS.append('django_celery_beat')
    if 'django_celery_beat' not in INSTALLED_APPS:
        INSTALLED_APPS.append('django_celery_beat')
except ImportError:
    pass

TENANT_MODEL = 'tenants.Client'
TENANT_DOMAIN_MODEL = 'tenants.Domain'
PUBLIC_SCHEMA_NAME = 'public'
SHOW_PUBLIC_IF_NO_TENANT_FOUND = True
# Database router required by django-tenants
DATABASE_ROUTERS = ('django_tenants.routers.TenantSyncRouter',)

MIDDLEWARE = [
    # Schema activation must run before auth / company context
    'apps.tenants.middleware.CombinedTenantMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'zitrflow_backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'zitrflow_backend.wsgi.application'

# Database (django-tenants PostgreSQL backend — schema-per-company)
DATABASES = {
    'default': {
        'ENGINE': 'django_tenants.postgresql_backend',
        'NAME': env('DB_NAME', default='Zitr Task'),
        'USER': env('DB_USER', default='postgres'),
        'PASSWORD': env('DB_PASSWORD', default=''),
        'HOST': env('DB_HOST', default='localhost'),
        'PORT': env('DB_PORT', default='5432'),
    }
}

# Custom User Model
AUTH_USER_MODEL = 'users.User'

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Allow large checklist / bulk-upload files (CSV/Excel with 150+ rows is tiny;
# these limits also cover larger checklist docx payloads).
DATA_UPLOAD_MAX_NUMBER_FIELDS = 100000      # default is 1000
DATA_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024   # 50 MB (default is 2.5 MB)
FILE_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024   # 50 MB — keep bulk files in memory for pandas

# Short-lived cache for RolePermission resolution (Phase E)
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'zitrflow-rbac',
    }
}

# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# REST Framework
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        *(['apps.users.erp_auth.ERPJWTAuthentication'] if ERP_INTEGRATED else []),
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ),
    'DEFAULT_PAGINATION_CLASS': 'zitrflow_backend.pagination.StandardResultsSetPagination',
    'PAGE_SIZE': 25,
    'DEFAULT_RENDERER_CLASSES': (
        'rest_framework.renderers.JSONRenderer',
    ),
    'DEFAULT_PARSER_CLASSES': (
        'rest_framework.parsers.JSONParser',
        'rest_framework.parsers.FormParser',
        'rest_framework.parsers.MultiPartParser',
    ),
}

# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# JWT — must use the same SECRET_KEY as User service when ERP_AUTH_MODE=integrated
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=env.int('JWT_ACCESS_TOKEN_LIFETIME_MINUTES', default=60)),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=env.int('JWT_REFRESH_TOKEN_LIFETIME_DAYS', default=7)),
    # Keep False under SSO so portal/modules can share one refresh token.
    'ROTATE_REFRESH_TOKENS': env.bool('JWT_ROTATE_REFRESH_TOKENS', default=False),
    'BLACKLIST_AFTER_ROTATION': env.bool('JWT_BLACKLIST_AFTER_ROTATION', default=False),
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
    'SIGNING_KEY': SECRET_KEY,
}

# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# CORS
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_HEADERS = [
    'accept', 'accept-encoding', 'authorization', 'content-type',
    'dnt', 'origin', 'user-agent', 'x-csrftoken', 'x-requested-with',
    'x-company-id', 'x-tenant-host', 'x-tenant-schema', 'x-schema-name', 'x-branch-id',
]

CSRF_TRUSTED_ORIGINS = [
    # Production Zitr Task
    'https://zitrflow.zitrapps.com',
    'https://zitrflow-backend.zitrapps.com',
    # Production User portal (SSO / redirects)
    'https://erp.zitrapps.com',
    'https://user-module-erp.zitrapps.com',
    # UAT Zitr Task (extra server — additive, does not replace prod)
    'https://Zitr Task.zitrapps.com',
    'https://Zitr Task-backend.zitrapps.com',
    # UAT User portal
    'https://zitrflow-uat.zitrapps.com',
    'https://user-module-erp-prod.zitrapps.com',
]
# Optional: append extra origins without replacing defaults (comma-separated)
_csrf_extra = env('CSRF_TRUSTED_ORIGINS_EXTRA', default='')
if _csrf_extra:
    for origin in _csrf_extra.split(','):
        origin = origin.strip()
        if origin and origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(origin)

# ---------------------------------------------------------------------------
# Email (Forgot Password / SMTP) — configure via env; never hardcode secrets
# Maps from EmailService-style config: Host/Port/Username/Password/EnableSsl
# ---------------------------------------------------------------------------
FRONTEND_URL = env('FRONTEND_URL', default='http://localhost:3012').rstrip('/')
PUBLIC_APP_URL = env('PUBLIC_APP_URL', default=FRONTEND_URL).rstrip('/')

EMAIL_BACKEND = env(
    'EMAIL_BACKEND',
    default='django.core.mail.backends.smtp.EmailBackend',
)
EMAIL_HOST = env('EMAIL_HOST', default='smtp.gmail.com')
EMAIL_PORT = env.int('EMAIL_PORT', default=587)
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
# Gmail app passwords are often pasted with spaces — strip them.
EMAIL_HOST_PASSWORD = str(env('EMAIL_HOST_PASSWORD', default='')).replace(' ', '')
_email_ssl = env.bool('EMAIL_USE_SSL', default=False)
_email_tls = env.bool('EMAIL_USE_TLS', default=True)
# Port 587 → STARTTLS; 465 → implicit SSL (EmailService EnableSsl maps to TLS on 587).
if EMAIL_PORT == 465 or (_email_ssl and EMAIL_PORT != 587):
    EMAIL_USE_SSL = True
    EMAIL_USE_TLS = False
else:
    EMAIL_USE_SSL = False
    EMAIL_USE_TLS = True if EMAIL_PORT == 587 else _email_tls
DEFAULT_FROM_EMAIL = env(
    'DEFAULT_FROM_EMAIL',
    default=EMAIL_HOST_USER or 'noreply@zitr.task',
)
# When True (DEBUG only), password-reset API may also return uid/token if mail was not sent.
EMAIL_DEV_EXPOSE_RESET_TOKEN = env.bool('EMAIL_DEV_EXPOSE_RESET_TOKEN', default=DEBUG)

# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Celery
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
CELERY_BROKER_URL = env('CELERY_BROKER_URL', default='redis://localhost:6379/0')
CELERY_RESULT_BACKEND = env('CELERY_RESULT_BACKEND', default='redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_TIMEZONE = 'UTC'
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'

from celery.schedules import crontab
CELERY_BEAT_SCHEDULE = {
    # Runs every day at midnight UTC — generates today's recurring task occurrences
    'spawn-due-recurring-tasks-daily': {
        'task': 'tasks.spawn_due_recurring_tasks',
        'schedule': crontab(hour=0, minute=0),
    },
}


SWAGGER_SETTINGS = {
    'SECURITY_DEFINITIONS': {
        'Bearer': {
            'type': 'apiKey',
            'name': 'Authorization',
            'in': 'header'
        }
    },
    'USE_SESSION_AUTH': False,
}

# ---------------------------------------------------------------------------
# Sentry (Zitr Task backend only — set SENTRY_DSN to enable)
# ---------------------------------------------------------------------------
SENTRY_DSN = env('SENTRY_DSN', default='')
SENTRY_ENVIRONMENT = env(
    'SENTRY_ENVIRONMENT',
    default='development' if DEBUG else 'production',
)
if SENTRY_DSN:
    import sentry_sdk

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=SENTRY_ENVIRONMENT,
        traces_sample_rate=0.1,
        send_default_pii=False,
    )

