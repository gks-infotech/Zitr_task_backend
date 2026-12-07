# Zitr Task — unified schema multi-tenancy

Single application (no separate SSO portal required).

## Layout

| Schema | Contents |
|--------|----------|
| `public` | `PlatformAdmin`, `Client`, `Domain`, `OnboardingToken` (registry + payment onboarding) |
| `<company>` e.g. `acme` | Company profile, users, RBAC, tasks, projects, … |

Tenant resolution (middleware):

1. `/api/v1/platform/*` and internal paths → stay on `public`
2. `X-Tenant-Schema` header
3. Host / subdomain → `Domain` row
4. Optional local fallback → `STANDALONE_SCHEMA_NAME` (`club`)

## Auth modes

| Mode | Backend `.env` | Notes |
|------|----------------|-------|
| **Unified (default)** | `ERP_AUTH_MODE=standalone`<br>`ALLOW_STANDALONE_LOGIN=true`<br>`SSO_ENFORCE_ONLY=false` | Company login via `/api/v1/auth/`; Platform Admin via `/api/v1/platform/` |
| Legacy integrated | `ERP_AUTH_MODE=integrated` | Optional; external JWT — not required |

Frontend:

```
VITE_ERP_AUTH_MODE=standalone
VITE_SSO_ENFORCE_ONLY=false
VITE_TENANT_SCHEMA=club   # local fallback only
```

Leave `VITE_PORTAL_URL` / `VITE_PORTAL_API_URL` empty.

## Bootstrap (clean DB)

```bash
python manage.py migrate_zitr_schemas --bootstrap-standalone
python manage.py bootstrap_platform_admin --email admin@zitr.local --password 'ChangeMe!'
```

Jenkins / prod (public only, then onboard companies):

```bash
python manage.py migrate_zitr_schemas --no-tenants
python manage.py bootstrap_platform_admin --email ops@yourdomain --password '...'
```

## Payment → Platform → company schema

1. Payment completes → Platform Admin (or payment webhook) creates an onboarding token:
   `POST /api/v1/platform/onboarding-links/`
2. Customer opens `FRONTEND_URL/onboard?token=…`
3. Validate: `GET /api/v1/platform/onboard/validate/?token=…`
4. Submit org + subdomain (+ admin password):
   `POST /api/v1/platform/onboard/complete/`
5. Backend creates `Client` + `Domain` in `public`, migrates `<schema>`, seeds company admin in that schema.

Subdomain availability: `GET /api/v1/platform/onboard/subdomain-available/?subdomain=acme`

## Drop leftover schemas (Nutrisway / Nutriflare)

Cleanup runs **automatically** on app startup and after `migrate_zitr_schemas`
(`apps.tenants.legacy_cleanup`). Force manually:

```bash
python manage.py purge_legacy_tenants
python manage.py purge_legacy_tenants --dry-run
python manage.py drop_orphan_schema --list-orphans
```

## Shared vs tenant apps (clean migrate)

Do **not** put `django.contrib.auth`, `django.contrib.admin`, or `token_blacklist` in `SHARED_APPS` — `AUTH_USER_MODEL` is tenant-only (`users.User`). Shared migrate would fail with `relation "users_user" does not exist`.

RBAC `post_migrate` seeding skips the `public` schema.

## Headers

| Header | Use |
|--------|-----|
| `Authorization: Bearer …` | Company JWT or Platform Admin JWT |
| `X-Tenant-Schema` | Explicit schema (local / API clients) |
| `X-Tenant-Host` | Domain-based resolve |
| `X-Branch-Id` | Branch scope inside schema |
| `X-ERP-Internal-Key` | Legacy S2S provision (optional) |
