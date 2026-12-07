# Auth JWT notes (Zitr Task)

## Unified multi-tenant mode (current default)

Zitr Task is a **single application**. Platform Admin + onboarding tokens live in
`public`; company users and product data live in each company schema.
Company login uses `/api/v1/auth/` (SimpleJWT). Platform Admin uses
`/api/v1/platform/auth/` (separate `platform_admin_id` claim).

See `SCHEMA_TENANCY.md` for subdomain + payment onboarding.

## Legacy: Central Auth / SSO portal contract (optional)

The sections below remain for optional `ERP_AUTH_MODE=integrated` only.
They are **not required** for the unified single-app deployment.

## Databases (legacy integrated)

| System | Database | Isolation |
|--------|----------|-----------|
| External SSO portal (optional) | Separate Postgres | Not used in unified mode |
| Zitr Task | Own Postgres | django-tenants: public = PlatformAdmin / Client / Domain / OnboardingToken; per-org schema = users + product data |

## Shared secret

- Both services must use the same `SECRET_KEY` for JWT signing (`SIMPLE_JWT['SIGNING_KEY']`).
- Rotate by updating both services together (or dual-key window).

## Access token claims (required)

| Claim | Type | Description |
|-------|------|-------------|
| `user_id` | UUID string | Central user id (also local `users.User.id` inside the company schema) |
| `email` | string | User email |
| `tenant_id` | UUID/string | Portal tenant id → `tenants.Client.external_tenant_id` |
| `role_id` | UUID string | Tenant Settings → User hierarchy level id |
| `role_slug` | string | Derived from level name (`admin`, `manager`, `employee`, ...) |
| `role_name` | string | Level display name |
| `exp` | int | Expiry (unix) |
| `token_type` | string | Prefer `access` |

## Recommended optional claims

| Claim | Description |
|-------|-------------|
| `name` / `first_name` / `last_name` | Display name for local mirror |
| `tenant_name` | Company display name |
| `schema_name` | Portal schema name — mirrored as Zitr Task `Client.schema_name` when provisioning |
| `permission_codes` | Central/portal codes only — not Zitr Task module matrix |
| `branch_ids` | UUID list of User-service Branch ids the user may access |
| `default_branch_id` | Preferred branch UUID (or null) |
| `access_scope` | `all` = company-wide; `branch` = restrict to `branch_ids` |
| `is_active` | Mirror active flag into local user |

## Schema activation (Zitr Task)

1. Request hits Zitr Task API (connection starts on **public**).
2. `ERPJWTAuthentication` reads `tenant_id` / `schema_name`.
3. Looks up public `tenants.Client` by `external_tenant_id`.
4. `connection.set_tenant(client)` → all ORM queries run in that company schema.
5. Upserts in-schema `Company` profile + `User` mirror from JWT claims.

Optional client header: `X-Tenant-Schema` (or `X-Tenant-Host` → Domain row).

## Branch scoping (Zitr Task)

- Zitr Task mirrors User-service branches as `tenancy.Branch` rows keyed by `external_id` **inside the company schema**.
- Client sends active selection as header `X-Branch-Id` (Zitr Task Branch UUID).
- Head Office / Zonal Office / Branch units each hold **isolated** data within the schema.

## Auth modes

| `ERP_AUTH_MODE` | Login | JWT source |
|-----------------|-------|------------|
| `integrated` | Disabled in Zitr Task; portal issues JWT | Central User service |
| `standalone` | Local `/api/v1/auth/login/` against `STANDALONE_SCHEMA_NAME` | Zitr Task SimpleJWT |

## Tenant ID mapping

| User service (SSO portal) | Zitr Task |
|---------------------------|-----------|
| `tenants.Tenant.id` as JWT `tenant_id` | `tenants.Client.external_tenant_id` (public) |
| Portal PostgreSQL `schema_name` | Zitr Task `Client.schema_name` (same logical name, **different DB**) |
| Portal users in org schema | Zitr Task `users.User` mirrors in matching company schema |

## Provisioning (S2S)

Header: `X-ERP-Internal-Key`

| Endpoint | Purpose |
|----------|---------|
| `POST /api/v1/internal/erp/provision-company/` | Create `Client` + PostgreSQL schema + migrate + in-schema Company/RBAC |
| `POST /api/v1/internal/erp/sync-company-modules/` | Sync enabled modules / deactivate product |
| `POST /api/v1/internal/erp/sync-provision-user/` | Upsert user mirror **inside** company schema from portal payload |
| `POST /api/v1/internal/erp/sync-user-status/` | Activate/deactivate user in company schema |
| `POST /api/v1/internal/erp/delete-company/` | Drop company schema + delete Client |

Bootstrap (local / standalone):

```bash
python manage.py bootstrap_schema_tenancy --schema club --name "Local Club"
```

### SSO logout (browser)

Portal logout clears module FE sessions by loading each URL in `VITE_SSO_MODULE_URLS` with `?sso_logout=1` (hidden iframe). Modules must clear their own `localStorage` tokens on that query param.
