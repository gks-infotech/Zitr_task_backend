# Zitr Task schema multi-tenancy

## Layout

| Schema | Contents |
|--------|----------|
| `public` | `tenants.Client`, `tenants.Domain` (company registry) |
| `<company>` e.g. `club`, `acme` | Company profile, users (SSO mirrors), RBAC, tasks, projects, … |

SSO portal will be a **separate project/DB**. Schema tenancy is ready now; local login stays open until you flip the flags.

## Auth entry flags (no schema rework later)

| Phase | Backend `.env` | Frontend `.env` |
|-------|----------------|-----------------|
| **Now (dev)** | `ERP_AUTH_MODE=standalone`<br>`ALLOW_STANDALONE_LOGIN=true`<br>`SSO_ENFORCE_ONLY=false` | `VITE_ERP_AUTH_MODE=standalone`<br>`VITE_SSO_ENFORCE_ONLY=false`<br>`VITE_TENANT_SCHEMA=club` |
| **After SSO portal** | `ERP_AUTH_MODE=integrated`<br>`ALLOW_STANDALONE_LOGIN=false`<br>`SSO_ENFORCE_ONLY=true`<br>`SECRET_KEY` = portal secret | `VITE_ERP_AUTH_MODE=integrated`<br>`VITE_SSO_ENFORCE_ONLY=true`<br>`VITE_PORTAL_URL` / `VITE_PORTAL_API_URL` |

## Bootstrap (local)

```bash
python manage.py migrate_schemas --shared
python manage.py bootstrap_schema_tenancy --schema club --name "Local Club"
```

Standalone middleware auto-activates `STANDALONE_SCHEMA_NAME` (default `club`).

## SSO onboard (when portal exists)

1. Platform Admin enables Zitr Task for a company.
2. Portal calls `POST /api/v1/internal/erp/provision-company/` → schema + migrate + Company/RBAC.
3. Portal creates users → `sync-provision-user` into that schema.
4. User signs in via portal → JWT → Zitr Task activates schema + upserts user.

## Headers

| Header | Use |
|--------|-----|
| `Authorization: Bearer …` | SSO / local JWT |
| `X-Tenant-Schema` | Explicit schema (FE sends in standalone) |
| `X-Tenant-Host` | Domain-based resolve |
| `X-Branch-Id` | Branch scope inside schema |
| `X-ERP-Internal-Key` | S2S provision/sync |
