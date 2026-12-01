"""
Internal ERP provisioning endpoints (service-to-service).
Multi-product ready: product_code + enabled_modules payload.
"""
from __future__ import annotations

from django.conf import settings
from django.db import transaction
from django.utils.text import slugify
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.tenancy.models import Company
from apps.tenancy.module_catalog import effective_modules


def _internal_key() -> str:
    return getattr(settings, 'ERP_INTERNAL_KEY', None) or settings.SECRET_KEY


class InternalKeyPermission(BasePermission):
    """Authenticate service-to-service calls via shared internal key header."""

    message = (
        'Not allowed: invalid or missing X-ERP-Internal-Key. '
        'CRM ZITRFLOW_CRM_SYNC_API_KEY / ERP_INTERNAL_KEY must match Sprint ERP_INTERNAL_KEY.'
    )

    def has_permission(self, request, view):
        key = request.headers.get('X-ERP-Internal-Key', '')
        return bool(key) and key == _internal_key()


def _apply_enabled_modules(company: Company, raw_modules) -> list:
    """
    Accept full effective list or optional-only list from Platform Admin.
    Always merge core features.

    None â†’ leave existing value (or core-only if never set). Never expand to
    all optional modules — empty list means core-only.
    """
    from apps.tenancy.module_catalog import CORE_FEATURES, OPTIONAL_FEATURES

    if raw_modules is None:
        existing = list(company.enabled_modules or [])
        modules = existing if existing else list(CORE_FEATURES)
    else:
        modules = list(raw_modules) if isinstance(raw_modules, (list, tuple)) else []
        has_core = any(m in CORE_FEATURES for m in modules)
        if has_core:
            optional = [m for m in modules if m in OPTIONAL_FEATURES]
            modules = effective_modules(optional)
        else:
            modules = effective_modules(modules)
    company.enabled_modules = modules
    company.save(update_fields=['enabled_modules', 'updated_at'])
    return modules


class ProvisionCompanyView(APIView):
    """
    Create or update a Zitr Task Company linked to an ERP tenant UUID.
    Called by User-service when the zitrflow product is enabled for a tenant.
    Accepts enabled_modules for optional feature wiring.
    """

    permission_classes = [InternalKeyPermission]
    authentication_classes = []

    @transaction.atomic
    def post(self, request):
        tenant_id = str(request.data.get('external_tenant_id') or '').strip()
        name = (request.data.get('name') or '').strip()
        if not tenant_id or not name:
            return Response(
                {'detail': 'external_tenant_id and name are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_modules = request.data.get('enabled_modules', None)
        company = Company.objects.filter(external_tenant_id=tenant_id).first()
        if company:
            changed = []
            if company.name != name:
                company.name = name
                changed.append('name')
            # Re-activate soft-disabled tenants when User/CRM re-provisions.
            if not company.is_active:
                company.is_active = True
                changed.append('is_active')
            if changed:
                company.save(update_fields=[*changed, 'updated_at'])
            # Explicit list from User service; if omitted, keep current (or core-only)
            modules = _apply_enabled_modules(
                company,
                raw_modules if raw_modules is not None else (company.enabled_modules or None),
            )
            return Response({
                'id': str(company.id),
                'name': company.name,
                'slug': company.slug,
                'external_tenant_id': company.external_tenant_id,
                'enabled_modules': modules,
                'created': False,
                'reactivated': 'is_active' in changed,
            })

        base_slug = slugify(name) or f'tenant-{tenant_id[:8]}'
        slug = base_slug
        idx = 1
        while Company.objects.filter(slug=slug).exists():
            slug = f'{base_slug}-{idx}'
            idx += 1

        from apps.tenancy.module_catalog import CORE_FEATURES
        company = Company.objects.create(
            name=name,
            slug=slug,
            external_tenant_id=tenant_id,
            # Core-only until modules payload applied (empty optionals is valid)
            enabled_modules=list(CORE_FEATURES),
        )
        modules = _apply_enabled_modules(company, raw_modules if raw_modules is not None else [])
        from apps.rbac.services import seed_company_rbac
        seed_company_rbac(company)
        return Response({
            'id': str(company.id),
            'name': company.name,
            'slug': company.slug,
            'external_tenant_id': company.external_tenant_id,
            'enabled_modules': modules,
            'created': True,
        }, status=status.HTTP_201_CREATED)


class SyncCompanyModulesView(APIView):
    """
    Sync product feature entitlements for an existing company.
    Called by User-service after Platform Admin edits modules/features.
    """

    permission_classes = [InternalKeyPermission]
    authentication_classes = []

    def post(self, request):
        tenant_id = str(request.data.get('external_tenant_id') or '').strip()
        if not tenant_id:
            return Response(
                {'detail': 'external_tenant_id is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        company = Company.objects.filter(external_tenant_id=tenant_id).first()
        if not company:
            return Response(
                {'detail': 'Company not found.', 'found': False},
                status=status.HTTP_404_NOT_FOUND,
            )
        product_enabled = bool(request.data.get('product_enabled', True))
        if product_enabled:
            modules = _apply_enabled_modules(company, request.data.get('enabled_modules'))
            if not company.is_active:
                company.is_active = True
                company.save(update_fields=['is_active', 'updated_at'])
        else:
            # Disable product access — do not leave core features active
            company.enabled_modules = []
            company.is_active = False
            company.save(update_fields=['enabled_modules', 'is_active', 'updated_at'])
            modules = []
        return Response({
            'id': str(company.id),
            'external_tenant_id': company.external_tenant_id,
            'product_enabled': product_enabled,
            'is_active': company.is_active,
            'enabled_modules': modules,
            'found': True,
        })


class SyncUserStatusView(APIView):
    """
    Sync a user's active/inactive flag from User service into Zitr Task.
    Called when a tenant admin activates or deactivates a user centrally.
    """

    permission_classes = [InternalKeyPermission]
    authentication_classes = []

    def post(self, request):
        import uuid
        from django.contrib.auth import get_user_model

        User = get_user_model()
        raw_id = request.data.get('user_id')
        if raw_id is None or 'is_active' not in request.data:
            return Response(
                {'detail': 'user_id and is_active are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            user_uuid = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            return Response({'detail': 'Invalid user_id.'}, status=status.HTTP_400_BAD_REQUEST)

        is_active = bool(request.data.get('is_active'))
        user = User.objects.filter(id=user_uuid).first()
        if not user:
            email = (request.data.get('email') or '').strip().lower()
            if email:
                user = User.objects.filter(email__iexact=email).first()
        if not user:
            return Response({
                'user_id': str(user_uuid),
                'found': False,
                'is_active': is_active,
            })

        if user.is_active != is_active:
            user.is_active = is_active
            user.save(update_fields=['is_active', 'updated_at'])

        return Response({
            'user_id': str(user.id),
            'found': True,
            'is_active': user.is_active,
        })


class SyncProvisionUserView(APIView):
    """
    Create or update a Zitr Task user from the central User service.
    Called when a tenant admin creates/edits a user assigned to Zitr Task.
    """

    permission_classes = [InternalKeyPermission]
    authentication_classes = []

    @transaction.atomic
    def post(self, request):
        from apps.users.central_provision import upsert_user_from_central

        tenant_id = str(request.data.get('external_tenant_id') or '').strip()
        user_id = request.data.get('user_id')
        email = (request.data.get('email') or '').strip()
        if not tenant_id or not user_id or not email:
            return Response(
                {'detail': 'external_tenant_id, user_id, and email are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        company = Company.objects.filter(external_tenant_id=tenant_id, is_active=True).first()
        if not company:
            return Response(
                {'detail': 'Company not found or inactive.', 'found': False},
                status=status.HTTP_404_NOT_FOUND,
            )

        user, created = upsert_user_from_central(company, request.data)
        if not user:
            return Response(
                {'detail': 'Could not provision user.', 'found': False},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({
            'user_id': str(user.id),
            'email': user.email,
            'found': True,
            'created': created,
            'is_active': user.is_active,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


def _delete_company_hard(company: Company) -> None:
    """
    Remove a company and its tenant data.
    Deletes company-scoped rows that PROTECT users first, then deletes company
    (CASCADE removes users and remaining tenant data). Soft-deletes on ProtectedError.
    """
    from django.contrib.auth import get_user_model
    from django.db.models.deletion import ProtectedError

    User = get_user_model()

    company.owner = None
    company.save(update_fields=['owner', 'updated_at'])

    user_ids = list(User.objects.filter(company=company).values_list('pk', flat=True))

    # Company-scoped models that PROTECT User — delete before cascading users
    for import_path, model_name, filter_kwargs in (
        ('apps.follow_ups.models', 'FollowUp', {'company': company}),
        ('apps.reviews.models', 'Review', {'company': company}),
        ('apps.time_logs.models', 'TimeLog', {'company': company}),
        ('apps.projects.models', 'Project', {'company': company}),
        ('apps.tasks.models', 'Task', {'company': company}),
        ('apps.tasks.models', 'Subtask', {'company': company}),
        ('apps.activity_log.models', 'AuditEntry', {'company': company}),
    ):
        try:
            mod = __import__(import_path, fromlist=[model_name])
            getattr(mod, model_name).objects.filter(**filter_kwargs).delete()
        except Exception:
            pass

    try:
        from apps.comments.models import Comment
        if user_ids:
            Comment.objects.filter(author_id__in=user_ids).delete()
    except Exception:
        pass

    try:
        from apps.reviews.models import ReviewComment
        if user_ids:
            ReviewComment.objects.filter(author_id__in=user_ids).delete()
    except Exception:
        pass

    try:
        company.delete()
    except ProtectedError:
        import uuid as _uuid
        company.is_active = False
        company.external_tenant_id = None
        suffix = str(_uuid.uuid4())[:8]
        base_slug = (company.slug or 'company')[:50]
        company.slug = f'{base_slug}-del-{suffix}'
        company.name = f'{company.name} (deleted)'
        company.save(update_fields=[
            'is_active', 'external_tenant_id', 'slug', 'name', 'updated_at',
        ])
        User.objects.filter(company=company).update(is_active=False)


class DeleteCompanyView(APIView):
    """
    Delete (or soft-delete) a Zitr Task Company linked to an ERP tenant UUID.
    Called by User-service Platform Admin when a client/tenant is deleted.
    """

    permission_classes = [InternalKeyPermission]
    authentication_classes = []

    @transaction.atomic
    def post(self, request):
        tenant_id = str(request.data.get('external_tenant_id') or '').strip()
        if not tenant_id:
            return Response(
                {'detail': 'external_tenant_id is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        company = Company.objects.filter(external_tenant_id=tenant_id).first()
        if not company:
            return Response({
                'found': False,
                'deleted': False,
                'external_tenant_id': tenant_id,
            })

        company_id = str(company.id)
        name = company.name
        _delete_company_hard(company)

        # Confirm hard delete vs soft
        still = Company.objects.filter(pk=company_id).first()
        return Response({
            'found': True,
            'deleted': still is None,
            'soft_deleted': still is not None and not still.is_active,
            'id': company_id,
            'name': name,
            'external_tenant_id': tenant_id,
        })


def _resolve_company_owner(company: Company):
    """Prefer company.owner, then admin, then any active user."""
    from django.contrib.auth import get_user_model
    from apps.users.models import Role

    User = get_user_model()
    if company.owner_id and getattr(company.owner, 'is_active', False):
        return company.owner
    admin = User.objects.filter(company=company, is_active=True, role=Role.ADMIN).order_by('created_at').first()
    if admin:
        return admin
    return User.objects.filter(company=company, is_active=True).order_by('created_at').first()


def _resolve_project_owner(company: Company, data: dict):
    """
    Resolve project owner from payload owner_id / assignee_user_id / owner_email,
    else fall back to company admin.
    Returns (user, error_message).
    """
    from django.contrib.auth import get_user_model

    User = get_user_model()
    raw_id = (
        data.get('owner_id')
        or data.get('assignee_user_id')
        or data.get('owner')
        or ''
    )
    raw_id = str(raw_id).strip()
    raw_email = str(data.get('owner_email') or '').strip()

    if raw_id:
        user = User.objects.filter(company=company, pk=raw_id, is_active=True).first()
        if user:
            return user, None
        if raw_email:
            user = User.objects.filter(company=company, email__iexact=raw_email, is_active=True).first()
            if user:
                return user, None
        return None, (
            f'Assignee user {raw_id} was not found (or is inactive) in Zitr Task for this company. '
            'Ensure the user has Zitr Task access.'
        )

    if raw_email:
        user = User.objects.filter(company=company, email__iexact=raw_email, is_active=True).first()
        if user:
            return user, None

    owner = _resolve_company_owner(company)
    if not owner:
        return None, 'No active owner/admin user available for this company.'
    return owner, None


def _default_branch_for_company(company: Company):
    """
    Best-effort org unit for CRMâ†’Sprint creates.
    Prefer an explicit payload branch when present (handled by caller).
    When the tenant has a single active unit, stamp it; with multiple units
    leave null (project RBAC is membership/admin based, not org-unit based).
    """
    from apps.tenancy.models import Branch

    active = list(
        Branch.objects.filter(company=company, is_active=True).order_by('name')
    )
    if len(active) == 1:
        return active[0]
    # Prefer a unit literally named like a primary location only when unique HQ.
    hqs = [b for b in active if b.unit_type == Branch.UnitType.HEAD_OFFICE]
    if len(hqs) == 1:
        return hqs[0]
    return None


def _resolve_product_type_and_workflow(company: Company, data: dict):
    """
    Resolve product_type + work_model (+ optional workflow_template).
    When product_type is provided, work_model is always inherited from that ProductType
    (CRM convert no longer sends a manual Task/Workflow override).
    """
    from apps.product_types.models import ProductType, WorkflowTemplate

    prefs = (company.preferences or {}).get('project_defaults') or {}
    product_type = None

    raw_pt = data.get('product_type') or prefs.get('product_type') or prefs.get('default_product_type')
    if raw_pt:
        product_type = ProductType.objects.filter(company=company, pk=raw_pt, is_active=True).first()
        if product_type is None:
            product_type = ProductType.objects.filter(company=company, name__iexact=str(raw_pt), is_active=True).first()
        if product_type is None and raw_pt:
            return None, None, None, f'Product type "{raw_pt}" was not found or is inactive.'

    if product_type is None:
        # Legacy fallback when product_type omitted
        requested_wm = (data.get('work_model') or prefs.get('work_model') or '').strip()
        if requested_wm in ('task_based', 'workflow_based'):
            product_type = (
                ProductType.objects.filter(company=company, is_active=True, work_model=requested_wm)
                .order_by('created_at')
                .first()
            )
        if product_type is None:
            product_type = ProductType.objects.filter(company=company, is_active=True).order_by('created_at').first()

    if product_type is None:
        return None, None, None, 'No active product type configured for this company.'

    work_model = product_type.work_model or 'task_based'
    if work_model not in ('task_based', 'workflow_based'):
        work_model = 'task_based'

    workflow_template = None
    if work_model == 'workflow_based':
        raw_wf = data.get('workflow_template') or prefs.get('workflow') or prefs.get('workflow_template')
        if raw_wf:
            workflow_template = WorkflowTemplate.objects.filter(
                company=company, pk=raw_wf, is_active=True
            ).first()
        if workflow_template is None:
            workflow_template = (
                WorkflowTemplate.objects.filter(
                    company=company, is_active=True, product_types=product_type
                ).order_by('created_at').first()
                or WorkflowTemplate.objects.filter(company=company, is_active=True).order_by('created_at').first()
            )
        if workflow_template is None:
            return None, None, None, 'Workflow-based projects require an active workflow template.'

    return product_type, work_model, workflow_template, None


class CrmCreateProjectView(APIView):
    """
    Create a Zitr Task project from a CRM Won lead payload.
    Auth: X-ERP-Internal-Key only (service-to-service).
    """

    permission_classes = [InternalKeyPermission]
    authentication_classes = []

    @transaction.atomic
    def post(self, request):
        from apps.projects.models import Project, StageInstance
        from apps.tasks.models import Task
        from apps.activity_log.models import AuditEntry

        tenant_id = str(request.data.get('external_tenant_id') or '').strip()
        name = (request.data.get('name') or request.data.get('title') or '').strip()
        client_name = (request.data.get('client_name') or '').strip()
        crm_lead_id = str(request.data.get('crm_lead_id') or '').strip()

        if not tenant_id:
            return Response(
                {'detail': 'external_tenant_id is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not name:
            return Response(
                {'detail': 'name (or title) is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not client_name:
            client_name = name

        company = Company.objects.filter(external_tenant_id=tenant_id, is_active=True).first()
        if not company:
            inactive = Company.objects.filter(external_tenant_id=tenant_id, is_active=False).first()
            if inactive:
                return Response(
                    {
                        'detail': (
                            'Sprint company for this tenant is inactive. '
                            'Re-enable Zitr Task in Admin Portal or retry convert '
                            '(CRM will re-provision).'
                        ),
                        'found': False,
                        'error_code': 'COMPANY_INACTIVE',
                        'external_tenant_id': tenant_id,
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )
            return Response(
                {
                    'detail': 'Company not found for external_tenant_id.',
                    'found': False,
                    'error_code': 'COMPANY_NOT_PROVISIONED',
                    'external_tenant_id': tenant_id,
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        if crm_lead_id:
            existing = Project.objects.filter(company=company, crm_lead_id=crm_lead_id).first()
            if existing:
                return Response({
                    'id': str(existing.id),
                    'code': existing.code,
                    'name': existing.name,
                    'created': False,
                    'already_linked': True,
                })

        owner, owner_err = _resolve_project_owner(company, request.data)
        if owner_err:
            return Response({'detail': owner_err}, status=status.HTTP_400_BAD_REQUEST)

        product_type, work_model, workflow_template, err = _resolve_product_type_and_workflow(
            company, request.data
        )
        if err:
            return Response({'detail': err}, status=status.HTTP_400_BAD_REQUEST)

        prefs = (company.preferences or {}).get('project_defaults') or {}
        priority = (request.data.get('priority') or prefs.get('priority') or 'medium').lower()
        if priority not in ('low', 'medium', 'high', 'critical'):
            priority = 'medium'

        planned_start = request.data.get('planned_start_date') or None
        planned_end = request.data.get('planned_end_date') or None
        if planned_start in ('', None):
            planned_start = None
        if planned_end in ('', None):
            planned_end = None
        if planned_start and planned_end and str(planned_end) < str(planned_start):
            return Response(
                {'detail': 'planned_end_date must be on or after planned_start_date.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        prefix = name[:3].upper() if len(name) >= 3 else name.upper().ljust(3, 'X')
        total_projects = Project.objects.filter(company=company).count()
        new_code = f'{prefix}-{str(total_projects + 1).zfill(3)}'
        while Project.objects.filter(company=company, code__iexact=new_code).exists():
            total_projects += 1
            new_code = f'{prefix}-{str(total_projects + 1).zfill(3)}'

        deal_value = request.data.get('estimated_revenue') or request.data.get('deal_value')
        estimated_revenue = None
        if deal_value not in (None, ''):
            try:
                from decimal import Decimal, InvalidOperation
                estimated_revenue = Decimal(str(deal_value))
            except (InvalidOperation, TypeError, ValueError):
                estimated_revenue = None

        branch = _default_branch_for_company(company)

        project = Project.objects.create(
            company=company,
            branch=branch,
            name=name[:500],
            code=new_code,
            client_name=client_name[:255],
            client_contact_person=(request.data.get('client_contact_person') or '')[:255] or None,
            client_email=(request.data.get('client_email') or '') or None,
            client_phone=(request.data.get('client_phone') or '')[:50] or None,
            project_location=(request.data.get('city') or request.data.get('project_location') or '')[:255] or None,
            product_type=product_type,
            work_model=work_model,
            workflow_template=workflow_template,
            owner=owner,
            created_by=owner,
            priority=priority,
            status='active',
            planned_start_date=planned_start,
            planned_end_date=planned_end,
            description=(request.data.get('description') or '')[:5000],
            estimated_revenue=estimated_revenue,
            currency=(request.data.get('currency') or company.currency or 'USD')[:3],
            crm_lead_id=crm_lead_id or None,
            tags=[
                t for t in [
                    f"crm_lead:{crm_lead_id}" if crm_lead_id else '',
                    f"crm_code:{request.data.get('crm_lead_code')}" if request.data.get('crm_lead_code') else '',
                ] if t
            ],
        )

        if work_model == 'workflow_based' and workflow_template:
            for stage_def in workflow_template.stages.filter(is_active=True).order_by('order'):
                stage_instance = StageInstance.objects.create(
                    company=company,
                    project=project,
                    stage_definition=stage_def,
                    name=stage_def.name,
                    order=stage_def.order,
                    description=stage_def.description,
                    color=stage_def.color,
                    invoice_trigger=stage_def.invoice_trigger,
                    owner=owner,
                    planned_start_date=planned_start,
                    planned_end_date=planned_end,
                )
                for pt in stage_def.predefined_tasks.all():
                    Task.objects.create(
                        company=company,
                        project=project,
                        branch=project.branch,
                        stage_instance=stage_instance,
                        title=pt.name,
                        estimated_hours=pt.estimated_hours,
                        priority=pt.priority,
                        assignee=owner,
                        reviewer=pt.reviewer,
                        task_type=Task.TaskType.PREDEFINED,
                        status='created',
                        created_by=owner,
                        planned_start_date=planned_start,
                        due_date=planned_end,
                    )

        try:
            AuditEntry.objects.create(
                company=company,
                actor=owner,
                action='created',
                object_type='Project',
                object_id=project.id,
                object_repr=str(project),
                after_value={
                    'name': project.name,
                    'code': project.code,
                    'client_name': project.client_name,
                    'status': project.status,
                    'owner': str(owner.id),
                    'work_model': work_model,
                    'crm_lead_id': crm_lead_id,
                    'source': 'crm_won_convert',
                },
            )
        except Exception:
            pass

        # Notify only after the outer transaction commits so deep-links never
        # point at a project UUID that is not yet durable in the DB.
        project_id = project.id
        owner_id = owner.id

        def _notify_after_commit():
            try:
                from apps.notifications.services import NotificationService
                from apps.projects.models import Project as ProjectModel
                from django.contrib.auth import get_user_model

                UserModel = get_user_model()
                committed = ProjectModel.objects.filter(pk=project_id).first()
                recipient = UserModel.objects.filter(pk=owner_id).first()
                if committed and recipient:
                    NotificationService.notify_project_assigned(committed, recipient=recipient)
            except Exception:
                pass

        transaction.on_commit(_notify_after_commit)

        return Response({
            'id': str(project.id),
            'code': project.code,
            'name': project.name,
            'owner_id': str(owner.id),
            'branch_id': str(branch.id) if branch else None,
            'work_model': work_model,
            'product_type': str(product_type.id),
            'created': True,
        }, status=status.HTTP_201_CREATED)


class CrmConvertOptionsView(APIView):
    """
    Dropdown data for CRM Wonâ†’Sprint convert modal.
    Auth: X-ERP-Internal-Key only.
    Returns all active company users (any role) + active product types.
    """

    permission_classes = [InternalKeyPermission]
    authentication_classes = []

    def post(self, request):
        from django.contrib.auth import get_user_model
        from apps.product_types.models import ProductType

        User = get_user_model()
        tenant_id = str(request.data.get('external_tenant_id') or '').strip()
        if not tenant_id:
            return Response(
                {'detail': 'external_tenant_id is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        company = Company.objects.filter(external_tenant_id=tenant_id, is_active=True).first()
        if not company:
            inactive = Company.objects.filter(external_tenant_id=tenant_id, is_active=False).first()
            if inactive:
                return Response(
                    {
                        'detail': (
                            'Sprint company for this tenant is inactive. '
                            'Re-enable Zitr Task in Admin Portal or retry convert '
                            '(CRM will re-provision).'
                        ),
                        'found': False,
                        'error_code': 'COMPANY_INACTIVE',
                        'external_tenant_id': tenant_id,
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )
            return Response(
                {
                    'detail': 'Company not found for external_tenant_id.',
                    'found': False,
                    'error_code': 'COMPANY_NOT_PROVISIONED',
                    'external_tenant_id': tenant_id,
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        users = []
        for u in User.objects.filter(company=company, is_active=True).order_by('full_name', 'email'):
            users.append({
                'id': str(u.id),
                'name': (u.full_name or '').strip() or (u.email or ''),
                'full_name': (u.full_name or '').strip(),
                'email': u.email or '',
                'role': getattr(u, 'role', '') or '',
            })

        product_types = []
        for pt in ProductType.objects.filter(company=company, is_active=True).order_by('name'):
            product_types.append({
                'id': str(pt.id),
                'name': pt.name,
                'work_model': pt.work_model or 'task_based',
            })

        return Response({
            'external_tenant_id': tenant_id,
            'company_id': str(company.id),
            'company_name': company.name,
            'users': users,
            'product_types': product_types,
            'diagnostics': {
                'user_count': len(users),
                'product_type_count': len(product_types),
            },
        })
