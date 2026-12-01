"""
Company table-module registry API (built-ins + dynamic custom modules/fields).
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.models import CompanyTableModule, Role
from apps.users.table_registry import (
    BUILTIN_TABLE_MODULES,
    normalize_columns,
    slugify_table_key,
)


def _can_manage_registry(user) -> bool:
    return bool(
        user
        and user.is_authenticated
        and (
            getattr(user, 'is_superuser', False)
            or getattr(user, 'role', '') in (Role.ADMIN, Role.CEO, Role.MANAGER)
        )
    )


# Former Tasks list columns replaced by Execution Board layout
_OBSOLETE_TASK_COLUMN_IDS = {
    'title', 'project_name', 'assignee_name', 'due_date', 'status', 'actions',
}


def _merge_columns(base_cols, override_cols, table_key=None):
    """Prefer override order; keep unknown custom fields; append missing base cols."""
    base = normalize_columns(base_cols)
    override = normalize_columns(override_cols)
    if not override:
        return base
    base_map = {c['id']: c for c in base}
    obsolete = _OBSOLETE_TASK_COLUMN_IDS if table_key == 'tasks' else set()
    result = []
    seen = set()
    for col in override:
        if col['id'] in obsolete and col['id'] not in base_map:
            continue
        base_col = base_map.get(col['id'])
        if base_col:
            result.append({
                **base_col,
                'label': col.get('label') or base_col['label'],
                'visible': col.get('visible', True),
                'locked': bool(base_col.get('locked') or col.get('locked')),
            })
        else:
            result.append(col)
        seen.add(col['id'])
    for col in base:
        if col['id'] not in seen:
            result.append(col)
    return result


def build_registry_for_company(company):
    overrides = {}
    if company:
        for row in CompanyTableModule.objects.filter(company=company):
            overrides[row.table_key] = row

    results = []
    seen_keys = set()

    for builtin in BUILTIN_TABLE_MODULES:
        key = builtin['table_key']
        seen_keys.add(key)
        override = overrides.get(key)
        columns = _merge_columns(
            builtin['columns'],
            override.columns if override else [],
            table_key=key,
        )
        results.append({
            'table_key': key,
            'label': (override.label if override and override.label else builtin['label']),
            'description': (
                override.description if override and override.description
                else builtin.get('description', '')
            ),
            'columns': columns,
            'is_system': True,
            'is_custom': False,
            'can_delete_module': False,
        })

    # Custom company modules (not in builtins)
    for key, row in overrides.items():
        if key in seen_keys:
            continue
        results.append({
            'table_key': row.table_key,
            'label': row.label,
            'description': row.description or '',
            'columns': normalize_columns(row.columns),
            'is_system': False,
            'is_custom': True,
            'can_delete_module': True,
            'id': str(row.id),
        })

    results.sort(key=lambda m: (0 if m['is_system'] else 1, m['label'].lower()))
    return results


class TableModuleRegistryListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = getattr(request.user, 'company', None)
        return Response({'results': build_registry_for_company(company)})

    def post(self, request):
        """Create a custom module OR add a field to an existing module."""
        if not _can_manage_registry(request.user):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        company = getattr(request.user, 'company', None)
        if not company:
            return Response({'detail': 'No company context.'}, status=status.HTTP_400_BAD_REQUEST)

        action = (request.data.get('action') or 'add_module').strip().lower()

        if action in ('add_field', 'field'):
            return self._add_field(request, company)
        return self._add_module(request, company)

    def _add_module(self, request, company):
        label = (request.data.get('label') or '').strip()
        table_key = slugify_table_key(request.data.get('table_key') or label)
        description = (request.data.get('description') or '').strip()
        columns = normalize_columns(request.data.get('columns') or [])

        if not label or not table_key:
            return Response(
                {'detail': 'label (and valid table_key) are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        builtin_keys = {m['table_key'] for m in BUILTIN_TABLE_MODULES}
        if table_key in builtin_keys or CompanyTableModule.objects.filter(
            company=company, table_key=table_key
        ).exists():
            return Response(
                {'detail': f'Module "{table_key}" already exists.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not columns:
            columns = [
                {'id': 'name', 'label': 'Name', 'visible': True, 'locked': False},
                {'id': 'actions', 'label': 'Actions', 'visible': True, 'locked': True},
            ]

        row = CompanyTableModule.objects.create(
            company=company,
            table_key=table_key,
            label=label,
            description=description,
            columns=columns,
            is_system_override=False,
        )
        return Response({
            'message': 'Module created.',
            'module': {
                'table_key': row.table_key,
                'label': row.label,
                'description': row.description,
                'columns': row.columns,
                'is_system': False,
                'is_custom': True,
                'can_delete_module': True,
                'id': str(row.id),
            },
        }, status=status.HTTP_201_CREATED)

    def _add_field(self, request, company):
        table_key = slugify_table_key(request.data.get('table_key') or '')
        field_id = slugify_table_key(request.data.get('field_id') or request.data.get('id') or '')
        field_label = (request.data.get('field_label') or request.data.get('label') or field_id).strip()

        if not table_key or not field_id or not field_label:
            return Response(
                {'detail': 'table_key, field_id, and field_label are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        builtin = next((m for m in BUILTIN_TABLE_MODULES if m['table_key'] == table_key), None)
        row = CompanyTableModule.objects.filter(company=company, table_key=table_key).first()

        if row:
            current = normalize_columns(row.columns)
        elif builtin:
            current = normalize_columns(builtin['columns'])
        else:
            return Response(
                {'detail': f'Module "{table_key}" not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        if any(c['id'] == field_id for c in current):
            return Response(
                {'detail': f'Field "{field_id}" already exists on this module.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if any((c.get('label') or '').strip().lower() == field_label.lower() for c in current):
            return Response(
                {'detail': f'Field label "{field_label}" already exists on this module.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Insert before locked actions column when present.
        new_col = {
            'id': field_id,
            'label': field_label,
            'visible': True,
            'locked': False,
        }
        actions_idx = next((i for i, c in enumerate(current) if c['id'] == 'actions'), -1)
        if actions_idx >= 0:
            current.insert(actions_idx, new_col)
        else:
            current.append(new_col)

        if row:
            row.columns = current
            if not row.label and builtin:
                row.label = builtin['label']
            row.save(update_fields=['columns', 'updated_at'])
        else:
            row = CompanyTableModule.objects.create(
                company=company,
                table_key=table_key,
                label=builtin['label'] if builtin else table_key,
                description=builtin.get('description', '') if builtin else '',
                columns=current,
                is_system_override=bool(builtin),
            )

        return Response({
            'message': 'Field added.',
            'module': {
                'table_key': row.table_key,
                'label': row.label,
                'description': row.description,
                'columns': row.columns,
                'is_system': bool(builtin),
                'is_custom': not bool(builtin),
                'can_delete_module': not bool(builtin),
                'id': str(row.id),
            },
        }, status=status.HTTP_201_CREATED)


class TableModuleRegistryDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, table_key):
        if not _can_manage_registry(request.user):
            return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        company = getattr(request.user, 'company', None)
        key = slugify_table_key(table_key)
        builtin_keys = {m['table_key'] for m in BUILTIN_TABLE_MODULES}
        if key in builtin_keys:
            return Response(
                {'detail': 'Built-in modules cannot be deleted.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        deleted, _ = CompanyTableModule.objects.filter(
            company=company, table_key=key, is_system_override=False
        ).delete()
        return Response({'status': 'success', 'deleted': deleted > 0, 'table_key': key})
