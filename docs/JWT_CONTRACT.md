# Central Auth JWT Contract (Zitrflow module)

Shared between the central User/Auth service and Zitrflow.

## Shared secret

- Both services must use the same `SECRET_KEY` for JWT signing (`SIMPLE_JWT['SIGNING_KEY']`).
- Rotate by updating both services together (or dual-key window).

## Access token claims (required)

| Claim | Type | Description |
|-------|------|-------------|
| `user_id` | UUID string | Central user id (also local `users.User.id`) |
| `email` | string | User email |
| `tenant_id` | UUID/string | Central company/tenant id â†’ `Company.external_tenant_id` |
| `role_id` | UUID string | Tenant Settings â†’ User hierarchy level id (`UserHierarchyLevel`) |
| `role_slug` | string | Derived from level name (`admin`, `manager` for Team Lead, `employee`, ...) |
| `role_name` | string | Level display name (e.g. Admin, Team Lead, Employee) |
| `exp` | int | Expiry (unix) |
| `token_type` | string | Prefer `access` |

## Recommended optional claims

| Claim | Description |
|-------|-------------|
| `name` / `first_name` / `last_name` | Display name for local mirror |
| `tenant_name` | Company display name (lazy provision) |
| `permission_codes` | **Central/portal codes only** — not Zitrflow module matrix |
| `branch_ids` | UUID list of User-service Branch ids the user may access |
| `default_branch_id` | Preferred branch UUID (or null) |
| `access_scope` | `all` = company-wide (no branch filter); `branch` = restrict to `branch_ids` |

## Branch scoping (Zitr Task)

- Zitr Task mirrors User-service branches as `tenancy.Branch` rows keyed by `external_id`.
- Client sends active selection as header `X-Branch-Id` (Zitr Task Branch UUID).
- Head Office / Zonal Office / Branch units each hold **isolated** data; selecting a unit shows only records tagged to that exact unit (no roll-up to children or siblings).
- When `access_scope=all` and multiple branches are enabled, the user can switch between all org units synced from the User service.
- When `access_scope=branch`, Zitr Task filters by the active unit from `X-Branch-Id`.
- JWT may include `multiple_branches_enabled` and `org_units` so Zitr Task can mirror hierarchy without an HTTP sync.

## What is NOT in the JWT

Zitrflow roleâ†’permission mappings are **not** embedded. Zitrflow loads them from its own `RolePermission` table using `role_id` (preferred) or `role_slug`.

## Auth modes

| `ERP_AUTH_MODE` | Login | JWT source |
|-----------------|-------|------------|
| `integrated` | Disabled in Zitrflow; portal issues JWT | Central User service |
| `standalone` | Local `/api/v1/auth/login/` | Zitrflow SimpleJWT (synthetic `role_id` from company + role slug) |

## Tenant ID mapping

| User service | Zitrflow |
|--------------|----------|
| `tenants.Tenant.id` (int, schema-per-tenant) as JWT `tenant_id` string | `Company.external_tenant_id` |
| PostgreSQL schema + subdomain (`acme.localhost`) | Single shared DB, company row isolation |
| Tenant `Role.id` UUID as JWT `role_id` | `RolePermission.central_role_id` |

- `GET {CENTRAL_AUTH_URL}/api/v1/internal/companies/{tenant_id}/roles/`  
  Header: `X-ERP-Internal-Key`  
  Response: `[{ "id", "name", "slug", "is_system", "is_active" }]`

- Existing: `POST /api/v1/internal/erp/provision-company/` on Zitrflow (called by central)
- User status: `POST /api/v1/internal/erp/sync-user-status/` on Zitrflow (called by central on activate/deactivate)
- User provision: `POST /api/v1/internal/erp/sync-provision-user/` on Zitrflow (called by central on user create/update with Zitr Task access)
  - Body: `{ "user_id": "<uuid>", "is_active": false }`
  - Header: `X-ERP-Internal-Key`
  - Sets local `User.is_active`; inactive users are rejected by `ERPJWTAuthentication`

### SSO logout (browser)

Portal logout clears module FE sessions by loading each URL in `VITE_SSO_MODULE_URLS` with `?sso_logout=1` (hidden iframe). Modules must clear their own `localStorage` tokens on that query param.
