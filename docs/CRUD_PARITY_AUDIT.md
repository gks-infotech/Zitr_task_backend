# Zitr Task CRUD + Local/Prod Parity Audit

Date: 2026-12-03  
Scope: Users, Tasks, Actions (Subtasks), Projects, Follow-ups, Reviews — list-after-create and server vs local.

## Executive summary

Primary production failure mode (**create succeeds, list empty / missing row**) was **multi-branch scope**, not schema tenancy alone:

1. Strict `apply_branch_scope` hides rows with `branch=null` when filtering is on.
2. Users list filtered by `users_for_active_branch` hid newly created users from non-matching units; **admins** creating users expected to see them immediately.
3. Users list query ignored `is_active` / `role` / `search` (no `filterset_fields`) and FE omitted `activeBranchId` from the React Query key.
4. `/users/summary/` 404 on server (FE KPI strip).

Schema tenancy remains ready; standalone login stays open until SSO flags flip.

## Module CRUD matrix

| Module | List | Create | Edit | Delete | List-after-create risk | Status after fix |
|--------|------|--------|------|--------|------------------------|------------------|
| **Users** | GET `/users/` | invite / create-employee | PATCH | deactivate | Branch filter + missing filters/summary | **Fixed** |
| **Tasks** | GET tasks list | TaskModal + perform_create | PATCH | archive/cancel | Null `branch` under strict scope | **Fixed** |
| **Actions (Subtasks)** | subtasks list | SubtaskModal | PATCH | delete | Same as tasks | **Fixed** |
| **Projects** | projects list | perform_create | PATCH | delete | Null branch | **Fixed** |
| **Follow-ups** | list | perform_create | PATCH | delete | Null branch | **Fixed** |
| **Reviews** | list | perform_create | PATCH | delete | Null branch | **Fixed** |

## Root causes (production-leaning)

| # | Cause | Why local often OK | Fix |
|---|--------|--------------------|-----|
| 1 | Admin Users list used branch membership filter | Local often single-branch / filtering off | Admins/CEOs see full company roster; stamp org access on create |
| 2 | Create without stamping active `branch` | Filtering disabled locally | `require_branch_for_create` / hard fail when filtering on |
| 3 | FE Users `queryKey` missing `activeBranchId` | No unit switcher locally | Key includes branch; refetch after create |
| 4 | UserViewSet missing filterset/search | Filters silently ignored | `filterset_fields` + `search_fields` + order `-created_at` |
| 5 | `/users/summary/` missing | KPIs fall back; list still works | `UserViewSet.summary` action |
| 6 | Schema mismatch (create vs list) | Single schema local | Middleware + JWT schema activation (prior work); keep `X-Tenant-Schema` in standalone |

## Fixes applied (this pass)

**Backend**
- `apps/users/user_access_sync.py` — admin full roster; `stamp_user_org_access_from_request`
- `apps/users/views.py` — filters, ordering, summary, stamp on invite/create-employee
- `apps/tenancy/branch_scope.py` — `require_branch_for_create`
- Tasks / Actions / Projects / Follow-ups / Reviews — refuse unscoped creates when branch filtering is on
- Test updated: `apps/users/tests/test_user_branch_filter.py`

**Frontend**
- `TempUsersPage.tsx` — branch in query keys; await invalidate + refetch after create

## Switch to SSO-only later

```
# backend
ERP_AUTH_MODE=integrated
ALLOW_STANDALONE_LOGIN=false
SSO_ENFORCE_ONLY=true

# frontend
VITE_ERP_AUTH_MODE=integrated
VITE_SSO_ENFORCE_ONLY=true
```

## Live empty-state / list-load fix (2026-12-03)

- Stale `X-Branch-Id` no longer 403s lists → silent fallback to default unit.
- FE `lib/listQuery.ts`: normalize envelopes; soft 403/404 → empty list.
- Tasks / Actions / Users / Follow-ups / Reviews / Projects: plain **"No … Found"** empty copy; hard errors keep Retry.

## Follow-up from audit agents (2026-12-03)

Applied after [Users CRUD audit](7049bb47-63c1-4dd0-aa38-fb3fd732e3d6), [Tasks/Actions audit](9c6cf0b2-5fa7-4568-a4d2-8fac23c80a3c), [Local/prod parity](54cb2a31-af03-4ed7-9e50-006666e9ffc2):

- Middleware standalone schema pin only when `ERP_AUTH_MODE=standalone` (never pin `club` under integrated SSO).
- Central sync: `access_scope=branch` with empty unit ids → treat as `all` (avoid invisible users).
- Schema-aware JWT refresh/logout views.
- Actions / Follow-ups / Tasks edit modal: `setPage(1)` after create/success so new rows aren’t stuck off-page.
- Expanded `env.sample` + frontend `.env.example`.

## Verification checklist (before next push)

- [ ] Create employee as admin → appears at top of Users list (active filter on)
- [ ] Multi-branch: switch unit → list refetch; admin still sees full roster
- [ ] Create Task / Action / Project / Follow-up / Review with unit selected → appears in list
- [ ] Create without unit selected (filtering on) → clear 403, not silent orphan
- [ ] GET `/api/v1/users/summary/` → 200 with totals
- [ ] Standalone login still works with `ERP_AUTH_MODE=standalone`
