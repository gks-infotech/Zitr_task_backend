"""
Product Types, Workflows, Stage Definitions, Status Reasons, and Checklist Repository views.
"""
import logging
from http.client import responses as HTTP_STATUS_CODES

from django.db.models import Count, F, Max, ProtectedError, Q

from rest_framework import generics, serializers, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
import pandas as pd
from django.db import transaction

from apps.activity_log.helpers import _get_client_ip, log_activity
from apps.activity_log.models import AuditEntry
from apps.tenancy.mixins import BranchScopedMixin
from apps.tenancy.permissions import ErpResourcePermission, SameTenantPermission

from .models import (
    ChecklistRepository, ChecklistTemplateItem, PredefinedTask, ProductFollowUpType,
    ProductType, StageDefinition, StatusReason, WorkflowStage, WorkflowTemplate,
)
from .serializers import (
    ChecklistRepositoryListSerializer, ChecklistRepositoryOptionSerializer,
    ChecklistRepositorySerializer, ChecklistTemplateItemSerializer, PredefinedTaskSerializer,
    ProductFollowUpTypeSerializer, ProductTypeListSerializer, ProductTypeOptionSerializer,
    ProductTypeSerializer, StageDefinitionListSerializer, StageDefinitionOptionSerializer,
    StageDefinitionSerializer, StatusReasonSerializer, WorkflowTemplateListSerializer,
    WorkflowTemplateOptionSerializer, WorkflowTemplateSerializer,
)

logger = logging.getLogger(__name__)

class ProductTypeListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = ProductTypeSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'product_types'
    branch_scope_strict = True
    # Newest first (LIFO) — OrderingFilter fallback when no ?ordering= is sent
    ordering = ['-created_at']
    ordering_fields = [
        'name', 'display_alias', 'work_model', 'is_active', 'created_at', 'updated_at',
    ]

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return ProductTypeListSerializer
        return ProductTypeSerializer

    def get_queryset(self):
        qs = ProductType.objects.filter(company=self.request.user.company)
        if self.request.method == 'GET':
            qs = qs.select_related('created_by', 'last_modified_by').prefetch_related('workflows')
        qs = self.filter_queryset_by_branch(qs)
        search = self.request.query_params.get('search', '').strip()
        if search:
            q_filter = Q(name__icontains=search) | Q(display_alias__icontains=search) | Q(work_model__icontains=search)
            if search.lower() == 'active':
                q_filter |= Q(is_active=True)
            elif search.lower() in ('inactive', 'archived'):
                q_filter |= Q(is_active=False)
            qs = qs.filter(q_filter)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
            
        name = self.request.query_params.get('name')
        if name:
            qs = qs.filter(name__icontains=name)
            
        display_alias = self.request.query_params.get('display_alias')
        if display_alias:
            qs = qs.filter(display_alias__icontains=display_alias)
            
        work_model__in = self.request.query_params.get('work_model__in')
        if work_model__in:
            qs = qs.filter(work_model__in=work_model__in.split(','))
            
        workflow_id = self.request.query_params.get('workflow')
        if workflow_id:
            qs = qs.filter(workflows__id=workflow_id)

        # Explicit default so pagination stays stable even if OrderingFilter is bypassed
        ordering = self.request.query_params.get('ordering')
        if ordering:
            allowed = {x for f in self.ordering_fields for x in (f, f'-{f}')}
            # Support comma-separated OrderingFilter style
            parts = [p.strip() for p in ordering.split(',') if p.strip()]
            safe = [p for p in parts if p in allowed]
            qs = qs.order_by(*(safe or ['-created_at']))
        else:
            qs = qs.order_by('-created_at')
            
        return qs
    def perform_create(self, serializer):
        try:
            if not self.request.user.company:
                raise serializers.ValidationError({'detail': 'Your account is not linked to any company.'})
            pt = serializer.save(company=self.request.user.company, created_by=self.request.user, last_modified_by=self.request.user, **self.branch_create_kwargs())
            log_activity(self.request, 'created', pt, object_type='ProductType', new_value={'name': pt.name, 'display_alias': pt.display_alias, 'work_model': pt.work_model, 'is_active': pt.is_active})
        except Exception as e:
            logger.error(f'Error in ProductTypeViewSet.perform_create: {e}')
            raise serializers.ValidationError({'detail': f'Failed to create Product Type: {str(e)}'})
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)


class ProductTypeOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal product-type rows for dropdowns / filters."""
    serializer_class = ProductTypeOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'product_types'
    pagination_class = None
    branch_scope_strict = True

    def get_queryset(self):
        qs = ProductType.objects.filter(company=self.request.user.company).only(
            'id', 'name', 'display_alias', 'is_active', 'company_id', 'branch_id', 'created_at',
        )
        qs = self.filter_queryset_by_branch(qs)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(display_alias__icontains=search))
        return qs.order_by('name')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
            status=status.HTTP_200_OK,
        )


class ProductTypeDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ProductTypeSerializer
    queryset = ProductType.objects.prefetch_related('workflows')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'product_types'
    branch_scope_strict = True
    def perform_update(self, serializer):
        try:
            old_pt = self.get_object()
            old_workflows = [str(w.id) for w in old_pt.workflows.all()]
            prev = {'name': old_pt.name, 'display_alias': old_pt.display_alias, 'description': old_pt.description, 'workflows': old_workflows, 'is_active': old_pt.is_active}
            pt = serializer.save(last_modified_by=self.request.user)
            new_workflows = [str(w.id) for w in pt.workflows.all()]
            nxt = {'name': pt.name, 'display_alias': pt.display_alias, 'description': pt.description, 'workflows': new_workflows, 'is_active': pt.is_active}
            changed_fields = [k for k in prev if prev.get(k) != nxt.get(k)]
            log_activity(self.request, 'updated', pt, object_type='ProductType', field_changed=', '.join(changed_fields) if changed_fields else None, previous_value=prev, new_value=nxt)
        except Exception as e:
            logger.error(f'Error in ProductTypeViewSet.perform_update: {e}')
            raise e
    def perform_destroy(self, instance):
        try:
            pt_name = instance.name
            pt_id = str(instance.id)
            prev = {'name': instance.name, 'display_alias': instance.display_alias, 'work_model': instance.work_model, 'is_active': instance.is_active}
            instance.delete()
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, ip_address=_get_client_ip(self.request), action='deleted', object_type='ProductType', object_id=pt_id, object_repr=pt_name, previous_value=prev, new_value=None, before_value=prev, after_value=None)
        except ProtectedError:
            raise serializers.ValidationError({'detail': 'Cannot delete this product type because it is in use by one or more projects.'})
        except Exception as e:
            logger.error(f'Error in ProductTypeViewSet.perform_destroy: {e}')
            raise serializers.ValidationError({'detail': 'Failed to delete product type.'})
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)

class ProductTypeArchiveAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProductTypeSerializer
    queryset = ProductType.objects.prefetch_related('workflows')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'product_types'
    branch_scope_strict = True
    def archive(self, request, pk=None):
        try:
            pt = self.get_object()
            if not pt.is_active:
                return Response({'detail': 'Already archived'}, status=status.HTTP_400_BAD_REQUEST)
            pt.is_active = False
            pt.last_modified_by = request.user
            pt.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            log_activity(request, 'archived', pt, object_type='ProductType', field_changed='is_active', previous_value='Active', new_value='Archived')
            return Response({'status': 'archived'})
        except Exception as e:
            logger.error(f'Error in ProductTypeViewSet.archive: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.archive(request, *args, **kwargs)

class ProductTypeReactivateAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ProductTypeSerializer
    queryset = ProductType.objects.prefetch_related('workflows')
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'product_types'
    branch_scope_strict = True
    def reactivate(self, request, pk=None):
        try:
            pt = self.get_object()
            if pt.is_active:
                return Response({'detail': 'Already active'}, status=status.HTTP_400_BAD_REQUEST)
            pt.is_active = True
            pt.last_modified_by = request.user
            pt.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            log_activity(request, 'reactivated', pt, object_type='ProductType', field_changed='is_active', previous_value='Archived', new_value='Active')
            return Response({'status': 'reactivated'})
        except Exception as e:
            logger.error(f'Error in ProductTypeViewSet.reactivate: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reactivate(request, *args, **kwargs)


class WorkflowTemplateListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = WorkflowTemplateSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'workflows'
    branch_scope_strict = True
    ordering = ['-created_at']
    ordering_fields = ['name', 'code', 'created_at', 'updated_at', 'is_active', 'version']

    def get_serializer_class(self):
        if self.request.method == 'GET':
            if self.request.query_params.get('include_stages') == 'true':
                return WorkflowTemplateSerializer
            return WorkflowTemplateListSerializer
        return WorkflowTemplateSerializer

    def get_queryset(self):
        qs = WorkflowTemplate.objects.filter(company=self.request.user.company)
        if self.request.method == 'GET' and self.request.query_params.get('include_stages') == 'true':
            qs = qs.prefetch_related('stages', 'stages__predefined_tasks')
        elif self.request.method == 'GET':
            qs = qs.select_related('created_by', 'last_modified_by').annotate(
                annotated_stage_count=Count('stages', distinct=True),
            )
        qs = self.filter_queryset_by_branch(qs)
        search = self.request.query_params.get('search', '').strip()
        if search:
            from django.db.models.functions import Cast
            from django.db.models import CharField
            qs = qs.annotate(
                version_str=Cast('version', output_field=CharField())
            )
            q_filter = Q(name__icontains=search) | Q(code__icontains=search) | Q(industry_tag__icontains=search) | Q(version_str__icontains=search)
            if search.lower() == 'active':
                q_filter |= Q(is_active=True)
            elif search.lower() in ('inactive', 'archived'):
                q_filter |= Q(is_active=False)
            qs = qs.filter(q_filter)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
            
        name = self.request.query_params.get('name')
        if name:
            qs = qs.filter(name__icontains=name)
            
        code = self.request.query_params.get('code')
        if code:
            qs = qs.filter(code__icontains=code)
            
        industry_tag = self.request.query_params.get('industry_tag')
        if industry_tag:
            qs = qs.filter(industry_tag__icontains=industry_tag)
            
        version = self.request.query_params.get('version')
        if version:
            qs = qs.filter(version=version)

        ordering = self.request.query_params.get('ordering')
        if ordering:
            qs = qs.order_by(ordering)
        else:
            qs = qs.order_by('-created_at')
            
        return qs
    def perform_create(self, serializer):
        try:
            wf = serializer.save(company=self.request.user.company, created_by=self.request.user, last_modified_by=self.request.user, **self.branch_create_kwargs())
            log_activity(self.request, 'created', wf, object_type='WorkflowTemplate', new_value={'name': wf.name, 'code': wf.code, 'is_active': wf.is_active})
        except Exception as e:
            logger.error(f'Error in WorkflowTemplateViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)


class WorkflowTemplateOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal workflow rows for dropdowns / filters."""
    serializer_class = WorkflowTemplateOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'workflows'
    pagination_class = None
    branch_scope_strict = True

    def get_queryset(self):
        qs = WorkflowTemplate.objects.filter(company=self.request.user.company).only(
            'id', 'name', 'code', 'is_active', 'company_id', 'branch_id', 'created_at',
        )
        qs = self.filter_queryset_by_branch(qs)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        return qs.order_by('name')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
            status=status.HTTP_200_OK,
        )


class WorkflowTemplateDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = WorkflowTemplateSerializer
    queryset = WorkflowTemplate.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'workflows'
    branch_scope_strict = True
    def perform_update(self, serializer):
        try:
            old_wf = self.get_object()
            prev = {'name': old_wf.name, 'code': old_wf.code, 'description': old_wf.description, 'is_active': old_wf.is_active}
            wf = serializer.save(last_modified_by=self.request.user, version=old_wf.version + 1)
            nxt = {'name': wf.name, 'code': wf.code, 'description': wf.description, 'is_active': wf.is_active}
            changed_fields = [k for k in prev if prev.get(k) != nxt.get(k)]
            log_activity(self.request, 'updated', wf, object_type='WorkflowTemplate', field_changed=', '.join(changed_fields) if changed_fields else None, previous_value=prev, new_value=nxt)
        except Exception as e:
            logger.error(f'Error in WorkflowTemplateViewSet.perform_update: {e}')
            raise e
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def perform_destroy(self, instance):
        try:
            wf_name = instance.name
            wf_id = str(instance.id)
            prev = {'name': instance.name, 'code': instance.code, 'is_active': instance.is_active}
            instance.delete()
            AuditEntry.objects.create(
                company=self.request.user.company,
                actor=self.request.user,
                ip_address=_get_client_ip(self.request),
                action='deleted',
                object_type='WorkflowTemplate',
                object_id=wf_id,
                object_repr=wf_name,
                previous_value=prev,
                before_value=prev,
                new_value=None,
                after_value=None
            )
        except ProtectedError:
            raise serializers.ValidationError({'detail': 'Cannot delete this workflow because it is in use by one or more projects.'})
        except Exception as e:
            logger.error(f'Error in WorkflowTemplateViewSet.perform_destroy: {e}')
            raise serializers.ValidationError({'detail': 'Failed to delete workflow.'})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)

class WorkflowTemplateArchiveAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = WorkflowTemplateSerializer
    queryset = WorkflowTemplate.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'workflows'
    branch_scope_strict = True
    def archive(self, request, pk=None):
        try:
            wf = self.get_object()
            if not wf.is_active:
                return Response({'detail': 'Already archived'}, status=status.HTTP_400_BAD_REQUEST)
            wf.is_active = False
            wf.last_modified_by = request.user
            wf.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            log_activity(request, 'archived', wf, object_type='WorkflowTemplate', field_changed='is_active', previous_value='Active', new_value='Archived')
            return Response({'status': 'archived'})
        except Exception as e:
            logger.error(f'Error in WorkflowTemplateViewSet.archive: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.archive(request, *args, **kwargs)

class WorkflowTemplateReactivateAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = WorkflowTemplateSerializer
    queryset = WorkflowTemplate.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'workflows'
    branch_scope_strict = True
    def reactivate(self, request, pk=None):
        try:
            wf = self.get_object()
            if wf.is_active:
                return Response({'detail': 'Already active'}, status=status.HTTP_400_BAD_REQUEST)
            wf.is_active = True
            wf.last_modified_by = request.user
            wf.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            log_activity(request, 'reactivated', wf, object_type='WorkflowTemplate', field_changed='is_active', previous_value='Archived', new_value='Active')
            return Response({'status': 'reactivated'})
        except Exception as e:
            logger.error(f'Error in WorkflowTemplateViewSet.reactivate: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reactivate(request, *args, **kwargs)


class StageDefinitionListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = StageDefinitionSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'stages'
    branch_scope_strict = True
    ordering = ['-created_at']
    ordering_fields = ['name', 'code', 'order', 'created_at', 'updated_at', 'is_active']

    def get_serializer_class(self):
        if self.request.method == 'GET':
            if self.request.query_params.get('include_predefined_tasks') == 'true':
                return StageDefinitionSerializer
            return StageDefinitionListSerializer
        return StageDefinitionSerializer

    def get_queryset(self):
        qs = StageDefinition.objects.filter(company=self.request.user.company)
        if self.request.method == 'GET':
            qs = qs.select_related('created_by', 'last_modified_by').prefetch_related('workflows')
            if self.request.query_params.get('include_predefined_tasks') == 'true':
                qs = qs.prefetch_related('predefined_tasks')
            else:
                qs = qs.annotate(
                    annotated_predefined_task_count=Count('predefined_tasks', distinct=True),
                )
        qs = self.filter_queryset_by_branch(qs)
        search = self.request.query_params.get('search', '').strip()
        if search:
            from django.db.models.functions import Cast
            from django.db.models import CharField
            qs = qs.annotate(
                order_str=Cast('order', output_field=CharField()),
                expected_duration_days_str=Cast('expected_duration_days', output_field=CharField())
            )
            q_filter = Q(name__icontains=search) | Q(code__icontains=search) | Q(order_str__icontains=search) | Q(expected_duration_days_str__icontains=search)
            if search.lower() == 'active':
                q_filter |= Q(is_active=True)
            elif search.lower() in ('inactive', 'archived'):
                q_filter |= Q(is_active=False)
            qs = qs.filter(q_filter)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            is_active_bool = is_active.lower() == 'true'
            qs = qs.filter(is_active=is_active_bool)

        name = self.request.query_params.get('name')
        if name:
            qs = qs.filter(name__icontains=name)

        code = self.request.query_params.get('code')
        if code:
            qs = qs.filter(code__icontains=code)

        order_val = self.request.query_params.get('order')
        if order_val:
            qs = qs.filter(order=order_val)
            
        expected_duration_days = self.request.query_params.get('expected_duration_days')
        if expected_duration_days:
            qs = qs.filter(expected_duration_days=expected_duration_days)

        workflow_id = self.request.query_params.get('workflow')
        if workflow_id:
            qs = qs.filter(workflows__id=workflow_id)

        ordering = self.request.query_params.get('ordering')
        if ordering:
            qs = qs.order_by(ordering)
        elif workflow_id:
            qs = qs.order_by('order')
        else:
            qs = qs.order_by('-created_at')
            
        return qs
    def perform_create(self, serializer):
        try:
            stage = serializer.save(company=self.request.user.company, created_by=self.request.user, last_modified_by=self.request.user, **self.branch_create_kwargs())
            tasks_data = self.request.data.get('predefined_tasks')
            if tasks_data is not None:
                self._save_predefined_tasks(stage, tasks_data)
            wf_id = self.request.data.get('workflow')
            if wf_id:
                pred_id = self.request.data.get('predecessor_stage')
                self._associate_workflow(stage, wf_id, pred_id)
            self.log_audit('created', stage, after_val={'name': stage.name, 'order': stage.order})
        except Exception as e:
            logger.error(f'Error in StageDefinitionViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

    def log_audit(self, action_name, stage, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='StageDefinition', object_id=stage.id, object_repr=stage.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit StageDefinitionViewSet: {e}')

    def _save_predefined_tasks(self, stage, tasks_data):
        if tasks_data is None:
            return
        company = self.request.user.company
        user = self.request.user
        existing_tasks = {str(task.id): task for task in stage.predefined_tasks.all()}
        new_task_ids = set()
        for t_data in tasks_data:
            task_id = str(t_data.get('id', ''))
            name = t_data.get('name')
            estimated_hours = t_data.get('estimated_hours')
            priority = t_data.get('priority', 'medium')
            is_mandatory = t_data.get('is_mandatory', True)
            if not name:
                continue
            if task_id and task_id in existing_tasks:
                task = existing_tasks[task_id]
                task.name = name
                task.estimated_hours = estimated_hours
                task.priority = priority
                task.is_mandatory = is_mandatory
                task.last_modified_by = user
                task.save()
                new_task_ids.add(task_id)
            else:
                task = PredefinedTask.objects.create(company=company, stage=stage, name=name, estimated_hours=estimated_hours, priority=priority, is_mandatory=is_mandatory, created_by=user, last_modified_by=user)
                new_task_ids.add(str(task.id))
        tasks_to_delete = [t.id for t_id, t in existing_tasks.items() if t_id not in new_task_ids]
        if tasks_to_delete:
            PredefinedTask.objects.filter(id__in=tasks_to_delete).delete()

    def _associate_workflow(self, stage, workflow_id, predecessor_id=None):
        if not workflow_id:
            return
        try:
            wf = WorkflowTemplate.objects.get(id=workflow_id, company=self.request.user.company)
            ws, created = WorkflowStage.objects.get_or_create(workflow=wf, stage=stage)
            if created or predecessor_id:
                if predecessor_id:
                    try:
                        pred_ws = WorkflowStage.objects.get(workflow=wf, stage_id=predecessor_id)
                        insert_order = pred_ws.order + 1
                        WorkflowStage.objects.filter(workflow=wf, order__gte=insert_order).exclude(id=ws.id).update(order=F('order') + 1)
                        ws.order = insert_order
                    except WorkflowStage.DoesNotExist:
                        max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                        ws.order = max_order + 1 if max_order is not None else 0
                else:
                    max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                    ws.order = max_order + 1 if max_order is not None else 0
                ws.save()
        except Exception as e:
            print(f'[StageDefinitionViewSet] Error associating workflow: {e}')


class StageDefinitionOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal stage-definition rows for dropdowns / filters."""
    serializer_class = StageDefinitionOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'stages'
    pagination_class = None
    branch_scope_strict = True

    def get_queryset(self):
        qs = StageDefinition.objects.filter(company=self.request.user.company).only(
            'id', 'name', 'code', 'order', 'is_active', 'company_id', 'branch_id', 'created_at',
        )
        qs = self.filter_queryset_by_branch(qs)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
        workflow_id = self.request.query_params.get('workflow')
        if workflow_id:
            qs = qs.filter(workflows__id=workflow_id).distinct()
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        return qs.order_by('order', 'name')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
            status=status.HTTP_200_OK,
        )


class StageDefinitionDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = StageDefinitionSerializer
    queryset = StageDefinition.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'stages'
    branch_scope_strict = True
    def perform_update(self, serializer):
        try:
            old_stage = self.get_object()
            before_val = {'name': old_stage.name, 'order': old_stage.order}
            stage = serializer.save(last_modified_by=self.request.user)
            tasks_data = self.request.data.get('predefined_tasks')
            if tasks_data is not None:
                self._save_predefined_tasks(stage, tasks_data)
            after_val = {'name': stage.name, 'order': stage.order}
            self.log_audit('updated', stage, before_val=before_val, after_val=after_val)
        except Exception as e:
            logger.error(f'Error in StageDefinitionViewSet.perform_update: {e}')
            raise e
    def perform_destroy(self, instance):
        try:
            stage_name = instance.name
            stage_id = str(instance.id)
            before_val = {'name': instance.name, 'order': instance.order, 'color': instance.color}
            instance.delete()
            # Log audit after deletion using saved values
            AuditEntry.objects.create(
                company=self.request.user.company,
                actor=self.request.user,
                ip_address=_get_client_ip(self.request),
                action='deleted',
                object_type='StageDefinition',
                object_id=stage_id,
                object_repr=stage_name,
                before_value=before_val,
                after_value=None
            )
        except ProtectedError:
            raise serializers.ValidationError({'detail': 'Cannot delete this stage because it is in use by one or more projects.'})
        except Exception as e:
            logger.error(f'Error in StageDefinitionViewSet.perform_destroy: {e}')
            raise serializers.ValidationError({'detail': 'Failed to delete stage.'})
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': str(e), 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)
    def log_audit(self, action_name, stage, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='StageDefinition', object_id=stage.id, object_repr=stage.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit StageDefinitionViewSet: {e}')
    def _save_predefined_tasks(self, stage, tasks_data):
        if tasks_data is None:
            return
        company = self.request.user.company
        user = self.request.user
        existing_tasks = {str(task.id): task for task in stage.predefined_tasks.all()}
        new_task_ids = set()
        for t_data in tasks_data:
            task_id = str(t_data.get('id', ''))
            name = t_data.get('name')
            estimated_hours = t_data.get('estimated_hours')
            priority = t_data.get('priority', 'medium')
            is_mandatory = t_data.get('is_mandatory', True)
            if not name:
                continue
            if task_id and task_id in existing_tasks:
                task = existing_tasks[task_id]
                task.name = name
                task.estimated_hours = estimated_hours
                task.priority = priority
                task.is_mandatory = is_mandatory
                task.last_modified_by = user
                task.save()
                new_task_ids.add(task_id)
            else:
                task = PredefinedTask.objects.create(company=company, stage=stage, name=name, estimated_hours=estimated_hours, priority=priority, is_mandatory=is_mandatory, created_by=user, last_modified_by=user)
                new_task_ids.add(str(task.id))
        tasks_to_delete = [t.id for t_id, t in existing_tasks.items() if t_id not in new_task_ids]
        if tasks_to_delete:
            PredefinedTask.objects.filter(id__in=tasks_to_delete).delete()
    def _associate_workflow(self, stage, workflow_id, predecessor_id=None):
        if not workflow_id:
            return
        try:
            wf = WorkflowTemplate.objects.get(id=workflow_id, company=self.request.user.company)
            ws, created = WorkflowStage.objects.get_or_create(workflow=wf, stage=stage)
            if created or predecessor_id:
                if predecessor_id:
                    try:
                        pred_ws = WorkflowStage.objects.get(workflow=wf, stage_id=predecessor_id)
                        insert_order = pred_ws.order + 1
                        WorkflowStage.objects.filter(workflow=wf, order__gte=insert_order).exclude(id=ws.id).update(order=F('order') + 1)
                        ws.order = insert_order
                    except WorkflowStage.DoesNotExist:
                        max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                        ws.order = max_order + 1 if max_order is not None else 0
                else:
                    max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                    ws.order = max_order + 1 if max_order is not None else 0
                ws.save()
        except Exception as e:
            print(f'[StageDefinitionViewSet] Error associating workflow: {e}')

class StageDefinitionArchiveAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = StageDefinitionSerializer
    queryset = StageDefinition.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'stages'
    branch_scope_strict = True
    def log_audit(self, action_name, stage, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='StageDefinition', object_id=stage.id, object_repr=stage.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit StageDefinitionViewSet: {e}')
    def _save_predefined_tasks(self, stage, tasks_data):
        if tasks_data is None:
            return
        company = self.request.user.company
        user = self.request.user
        existing_tasks = {str(task.id): task for task in stage.predefined_tasks.all()}
        new_task_ids = set()
        for t_data in tasks_data:
            task_id = str(t_data.get('id', ''))
            name = t_data.get('name')
            estimated_hours = t_data.get('estimated_hours')
            priority = t_data.get('priority', 'medium')
            is_mandatory = t_data.get('is_mandatory', True)
            if not name:
                continue
            if task_id and task_id in existing_tasks:
                task = existing_tasks[task_id]
                task.name = name
                task.estimated_hours = estimated_hours
                task.priority = priority
                task.is_mandatory = is_mandatory
                task.last_modified_by = user
                task.save()
                new_task_ids.add(task_id)
            else:
                task = PredefinedTask.objects.create(company=company, stage=stage, name=name, estimated_hours=estimated_hours, priority=priority, is_mandatory=is_mandatory, created_by=user, last_modified_by=user)
                new_task_ids.add(str(task.id))
        tasks_to_delete = [t.id for t_id, t in existing_tasks.items() if t_id not in new_task_ids]
        if tasks_to_delete:
            PredefinedTask.objects.filter(id__in=tasks_to_delete).delete()
    def _associate_workflow(self, stage, workflow_id, predecessor_id=None):
        if not workflow_id:
            return
        try:
            wf = WorkflowTemplate.objects.get(id=workflow_id, company=self.request.user.company)
            ws, created = WorkflowStage.objects.get_or_create(workflow=wf, stage=stage)
            if created or predecessor_id:
                if predecessor_id:
                    try:
                        pred_ws = WorkflowStage.objects.get(workflow=wf, stage_id=predecessor_id)
                        insert_order = pred_ws.order + 1
                        WorkflowStage.objects.filter(workflow=wf, order__gte=insert_order).exclude(id=ws.id).update(order=F('order') + 1)
                        ws.order = insert_order
                    except WorkflowStage.DoesNotExist:
                        max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                        ws.order = max_order + 1 if max_order is not None else 0
                else:
                    max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                    ws.order = max_order + 1 if max_order is not None else 0
                ws.save()
        except Exception as e:
            print(f'[StageDefinitionViewSet] Error associating workflow: {e}')
    def archive(self, request, pk=None):
        try:
            stage = self.get_object()
            if not stage.is_active:
                return Response({'detail': 'Already archived'}, status=status.HTTP_400_BAD_REQUEST)
            stage.is_active = False
            stage.last_modified_by = request.user
            stage.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            self.log_audit('archived', stage)
            return Response({'status': 'archived'})
        except Exception as e:
            logger.error(f'Error in StageDefinitionViewSet.archive: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.archive(request, *args, **kwargs)

class StageDefinitionReactivateAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = StageDefinitionSerializer
    queryset = StageDefinition.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'stages'
    branch_scope_strict = True
    def log_audit(self, action_name, stage, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='StageDefinition', object_id=stage.id, object_repr=stage.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit StageDefinitionViewSet: {e}')
    def _save_predefined_tasks(self, stage, tasks_data):
        if tasks_data is None:
            return
        company = self.request.user.company
        user = self.request.user
        existing_tasks = {str(task.id): task for task in stage.predefined_tasks.all()}
        new_task_ids = set()
        for t_data in tasks_data:
            task_id = str(t_data.get('id', ''))
            name = t_data.get('name')
            estimated_hours = t_data.get('estimated_hours')
            priority = t_data.get('priority', 'medium')
            is_mandatory = t_data.get('is_mandatory', True)
            if not name:
                continue
            if task_id and task_id in existing_tasks:
                task = existing_tasks[task_id]
                task.name = name
                task.estimated_hours = estimated_hours
                task.priority = priority
                task.is_mandatory = is_mandatory
                task.last_modified_by = user
                task.save()
                new_task_ids.add(task_id)
            else:
                task = PredefinedTask.objects.create(company=company, stage=stage, name=name, estimated_hours=estimated_hours, priority=priority, is_mandatory=is_mandatory, created_by=user, last_modified_by=user)
                new_task_ids.add(str(task.id))
        tasks_to_delete = [t.id for t_id, t in existing_tasks.items() if t_id not in new_task_ids]
        if tasks_to_delete:
            PredefinedTask.objects.filter(id__in=tasks_to_delete).delete()
    def _associate_workflow(self, stage, workflow_id, predecessor_id=None):
        if not workflow_id:
            return
        try:
            wf = WorkflowTemplate.objects.get(id=workflow_id, company=self.request.user.company)
            ws, created = WorkflowStage.objects.get_or_create(workflow=wf, stage=stage)
            if created or predecessor_id:
                if predecessor_id:
                    try:
                        pred_ws = WorkflowStage.objects.get(workflow=wf, stage_id=predecessor_id)
                        insert_order = pred_ws.order + 1
                        WorkflowStage.objects.filter(workflow=wf, order__gte=insert_order).exclude(id=ws.id).update(order=F('order') + 1)
                        ws.order = insert_order
                    except WorkflowStage.DoesNotExist:
                        max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                        ws.order = max_order + 1 if max_order is not None else 0
                else:
                    max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                    ws.order = max_order + 1 if max_order is not None else 0
                ws.save()
        except Exception as e:
            print(f'[StageDefinitionViewSet] Error associating workflow: {e}')
    def reactivate(self, request, pk=None):
        try:
            stage = self.get_object()
            if stage.is_active:
                return Response({'detail': 'Already active'}, status=status.HTTP_400_BAD_REQUEST)
            stage.is_active = True
            stage.last_modified_by = request.user
            stage.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            self.log_audit('reactivated', stage)
            return Response({'status': 'reactivated'})
        except Exception as e:
            logger.error(f'Error in StageDefinitionViewSet.reactivate: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reactivate(request, *args, **kwargs)

class StageDefinitionReorderAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = StageDefinitionSerializer
    queryset = StageDefinition.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'stages'
    branch_scope_strict = True
    def log_audit(self, action_name, stage, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='StageDefinition', object_id=stage.id, object_repr=stage.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit StageDefinitionViewSet: {e}')
    def _save_predefined_tasks(self, stage, tasks_data):
        if tasks_data is None:
            return
        company = self.request.user.company
        user = self.request.user
        existing_tasks = {str(task.id): task for task in stage.predefined_tasks.all()}
        new_task_ids = set()
        for t_data in tasks_data:
            task_id = str(t_data.get('id', ''))
            name = t_data.get('name')
            estimated_hours = t_data.get('estimated_hours')
            priority = t_data.get('priority', 'medium')
            is_mandatory = t_data.get('is_mandatory', True)
            if not name:
                continue
            if task_id and task_id in existing_tasks:
                task = existing_tasks[task_id]
                task.name = name
                task.estimated_hours = estimated_hours
                task.priority = priority
                task.is_mandatory = is_mandatory
                task.last_modified_by = user
                task.save()
                new_task_ids.add(task_id)
            else:
                task = PredefinedTask.objects.create(company=company, stage=stage, name=name, estimated_hours=estimated_hours, priority=priority, is_mandatory=is_mandatory, created_by=user, last_modified_by=user)
                new_task_ids.add(str(task.id))
        tasks_to_delete = [t.id for t_id, t in existing_tasks.items() if t_id not in new_task_ids]
        if tasks_to_delete:
            PredefinedTask.objects.filter(id__in=tasks_to_delete).delete()
    def _associate_workflow(self, stage, workflow_id, predecessor_id=None):
        if not workflow_id:
            return
        try:
            wf = WorkflowTemplate.objects.get(id=workflow_id, company=self.request.user.company)
            ws, created = WorkflowStage.objects.get_or_create(workflow=wf, stage=stage)
            if created or predecessor_id:
                if predecessor_id:
                    try:
                        pred_ws = WorkflowStage.objects.get(workflow=wf, stage_id=predecessor_id)
                        insert_order = pred_ws.order + 1
                        WorkflowStage.objects.filter(workflow=wf, order__gte=insert_order).exclude(id=ws.id).update(order=F('order') + 1)
                        ws.order = insert_order
                    except WorkflowStage.DoesNotExist:
                        max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                        ws.order = max_order + 1 if max_order is not None else 0
                else:
                    max_order = WorkflowStage.objects.filter(workflow=wf).exclude(id=ws.id).aggregate(Max('order'))['order__max']
                    ws.order = max_order + 1 if max_order is not None else 0
                ws.save()
        except Exception as e:
            print(f'[StageDefinitionViewSet] Error associating workflow: {e}')
    def reorder(self, request):
        try:
            stage_ids = request.data.get('stage_ids', [])
            if not stage_ids:
                return Response({'detail': 'stage_ids are required'}, status=status.HTTP_400_BAD_REQUEST)
            stages = list(self.filter_queryset_by_branch(StageDefinition.objects.filter(company=request.user.company, id__in=stage_ids)))
            stages_by_id = {str(stage.id): stage for stage in stages}
            updated_stages = []
            for index, stage_id in enumerate(stage_ids):
                if stage_id in stages_by_id:
                    stage = stages_by_id[stage_id]
                    stage.order = index
                    stage.last_modified_by = request.user
                    updated_stages.append(stage)
            StageDefinition.objects.bulk_update(updated_stages, ['order', 'last_modified_by'])
            AuditEntry.objects.create(company=request.user.company, actor=request.user, action='reordered_stages', object_type='StageDefinition', object_id=0, object_repr='Global Stages Reorder', after_value={'stage_ids': stage_ids})
            return Response({'status': 'reordered'})
        except Exception as e:
            logger.error(f'Error in StageDefinitionViewSet.reorder: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reorder(request, *args, **kwargs)


class PredefinedTaskListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = PredefinedTaskSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'stages'
    branch_scope_field = 'stage__branch_id'
    branch_scope_strict = True
    ordering = ['-created_at']

    def get_queryset(self):
        qs = PredefinedTask.objects.filter(company=self.request.user.company)
        qs = self.filter_queryset_by_branch(qs)
        stage_id = self.request.query_params.get('stage')
        if stage_id:
            qs = qs.filter(stage_id=stage_id)
        ordering = self.request.query_params.get('ordering')
        if ordering:
            qs = qs.order_by(ordering)
        else:
            qs = qs.order_by('-created_at')
        return qs
    def perform_create(self, serializer):
        try:
            task = serializer.save(company=self.request.user.company, created_by=self.request.user, last_modified_by=self.request.user)
            self.log_audit('created', task, after_val={'name': task.name})
        except Exception as e:
            logger.error(f'Error in PredefinedTaskViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def log_audit(self, action_name, task, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='PredefinedTask', object_id=task.id, object_repr=task.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit PredefinedTaskViewSet: {e}')

class PredefinedTaskDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = PredefinedTaskSerializer
    queryset = PredefinedTask.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'stages'
    branch_scope_field = 'stage__branch_id'
    branch_scope_strict = True
    def perform_update(self, serializer):
        try:
            old_task = self.get_object()
            before_val = {'name': old_task.name, 'stage_id': str(old_task.stage_id)}
            task = serializer.save(last_modified_by=self.request.user)
            after_val = {'name': task.name, 'stage_id': str(task.stage_id)}
            self.log_audit('updated', task, before_val=before_val, after_val=after_val)
        except Exception as e:
            logger.error(f'Error in PredefinedTaskViewSet.perform_update: {e}')
            raise e
    def perform_destroy(self, instance):
        try:
            self.log_audit('deleted', instance, before_val={'name': instance.name})
            instance.delete()
        except Exception as e:
            logger.error(f'Error in PredefinedTaskViewSet.perform_destroy: {e}')
            raise e
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)
    def log_audit(self, action_name, task, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='PredefinedTask', object_id=task.id, object_repr=task.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit PredefinedTaskViewSet: {e}')



class StatusReasonListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = StatusReasonSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'status_reasons'
    branch_scope_strict = True
    def get_queryset(self):
        qs = StatusReason.objects.filter(company=self.request.user.company)
        qs = self.filter_queryset_by_branch(qs)
        reason_type = self.request.query_params.get('reason_type')
        if reason_type:
            qs = qs.filter(reason_type=reason_type)
        return qs
    def perform_create(self, serializer):
        try:
            serializer.save(company=self.request.user.company, **self.branch_create_kwargs())
        except Exception as e:
            logger.error(f'Error in StatusReasonViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

class StatusReasonDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = StatusReasonSerializer
    queryset = StatusReason.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'status_reasons'
    branch_scope_strict = True
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)


class ProductFollowUpTypeListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = ProductFollowUpTypeSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'settings'
    branch_scope_strict = True
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get_queryset(self):
        qs = ProductFollowUpType.objects.filter(company=self.request.user.company)
        qs = self.filter_queryset_by_branch(qs)
        search = (self.request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(name__icontains=search)
        include_inactive = self.request.query_params.get('include_inactive') == 'true'
        if not include_inactive:
            qs = qs.filter(is_active=True)
        return qs.order_by('name')

    def perform_create(self, serializer):
        # Multipart/HTML BooleanField treats an omitted is_active as False.
        # New follow-up types should be active unless the client sets otherwise.
        save_kwargs = {'company': self.request.user.company, **self.branch_create_kwargs()}
        request_data = getattr(self.request, 'data', None)
        if request_data is None:
            request_data = getattr(self.request, 'POST', {})
        if 'is_active' not in request_data:
            save_kwargs['is_active'] = True
        serializer.save(**save_kwargs)

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {
                'data': response.data,
                'status_code': status.HTTP_200_OK,
                'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK],
            },
            status=status.HTTP_200_OK,
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response(
                {'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST},
                status=status.HTTP_400_BAD_REQUEST,
            )
        self.perform_create(serializer)
        return Response(
            {
                'status': 'success',
                'message': 'Product follow-up type created successfully.',
                'data': serializer.data,
                'status_code': status.HTTP_201_CREATED,
            },
            status=status.HTTP_201_CREATED,
        )


class ProductFollowUpTypeDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ProductFollowUpTypeSerializer
    queryset = ProductFollowUpType.objects.all()
    permission_classes = [IsAuthenticated]
    erp_resource = 'settings'
    branch_scope_strict = True
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get_queryset(self):
        return ProductFollowUpType.objects.filter(company=self.request.user.company)

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response(
            {
                'data': response.data,
                'status_code': status.HTTP_200_OK,
                'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK],
            },
            status=status.HTTP_200_OK,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        if not serializer.is_valid():
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response(
                {'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST},
                status=status.HTTP_400_BAD_REQUEST,
            )
        self.perform_update(serializer)
        return Response(
            {
                'status': 'success',
                'message': 'Product follow-up type updated successfully.',
                'data': serializer.data,
                'status_code': status.HTTP_200_OK,
            },
            status=status.HTTP_200_OK,
        )

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response(
            {
                'status': 'success',
                'message': 'Product follow-up type deleted successfully.',
                'status_code': status.HTTP_200_OK,
            },
            status=status.HTTP_200_OK,
        )


class ChecklistRepositoryListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = ChecklistRepositorySerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_strict = True
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get_serializer_class(self):
        if self.request.method == 'GET':
            include_items = self.request.query_params.get('include_items') == 'true'
            # summary=true stays lean (alias); default list is also lean
            if include_items:
                return ChecklistRepositorySerializer
            return ChecklistRepositoryListSerializer
        return ChecklistRepositorySerializer

    def get_queryset(self):
        qs = ChecklistRepository.objects.filter(company=self.request.user.company)
        include_items = self.request.query_params.get('include_items') == 'true'
        summary = str(self.request.query_params.get('summary', '')).lower() in ('1', 'true', 'yes')
        if self.request.method == 'GET' and include_items and not summary:
            qs = qs.prefetch_related('template_items')
        elif self.request.method == 'GET':
            qs = qs.select_related('created_by', 'last_modified_by').annotate(
                annotated_item_count=Count('template_items', distinct=True),
            )
        qs = self.filter_queryset_by_branch(qs)
        
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(name__icontains=search)
            
        name = self.request.query_params.get('name')
        if name:
            qs = qs.filter(name__icontains=name)
            
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            is_active_bool = is_active.lower() == 'true'
            qs = qs.filter(is_active=is_active_bool)
        elif self.request.method == 'GET' and self.request.query_params.get('include_archived') != 'true' and not self.request.query_params.get('is_active_in'):
            qs = qs.exclude(is_active=False)
            
        is_active_in = self.request.query_params.get('is_active_in')
        if is_active_in:
            statuses = [s.lower() == 'true' for s in is_active_in.split(',')]
            qs = qs.filter(is_active__in=statuses)
            
        category = self.request.query_params.get('category')
        if category:
            qs = qs.filter(category__contains=category)
            
        created_date = self.request.query_params.get('created_date')
        if created_date:
            qs = qs.filter(created_at__date=created_date)
            
        ordering = self.request.query_params.get('ordering')
        if ordering:
            qs = qs.order_by(ordering)
        else:
            qs = qs.order_by('-created_at')
            
        return qs
    def perform_create(self, serializer):
        try:
            name = serializer.validated_data.get('name')
            if ChecklistRepository.objects.filter(company=self.request.user.company, name__iexact=name).exists():
                raise serializers.ValidationError({'name': ['Checklist template with this name already exists.']})
            cl = serializer.save(company=self.request.user.company, created_by=self.request.user, last_modified_by=self.request.user, **self.branch_create_kwargs())
            self.log_audit('created', cl, after_val={'name': cl.name, 'category': cl.category})
        except Exception as e:
            logger.error(f'Error in ChecklistRepositoryViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

    def log_audit(self, action_name, checklist, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=checklist.id, object_repr=checklist.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistRepositoryViewSet: {e}')


class ChecklistRepositoryOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal checklist rows for dropdowns / filters."""
    serializer_class = ChecklistRepositoryOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'checklists'
    pagination_class = None
    branch_scope_strict = True

    def get_queryset(self):
        qs = ChecklistRepository.objects.filter(company=self.request.user.company).only(
            'id', 'name', 'category', 'is_active', 'company_id', 'branch_id', 'created_at',
        )
        qs = self.filter_queryset_by_branch(qs)
        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            qs = qs.filter(is_active=is_active.lower() == 'true')
        elif self.request.query_params.get('include_archived') != 'true':
            qs = qs.exclude(is_active=False)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(name__icontains=search)
        return qs.order_by('name')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
            status=status.HTTP_200_OK,
        )


class ChecklistRepositoryDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ChecklistRepositorySerializer
    queryset = ChecklistRepository.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_strict = True
    def perform_update(self, serializer):
        try:
            name = serializer.validated_data.get('name')
            if name and ChecklistRepository.objects.filter(company=self.request.user.company, name__iexact=name).exclude(id=self.get_object().id).exists():
                raise serializers.ValidationError({'name': ['Checklist template with this name already exists.']})
            old_cl = self.get_object()
            before_val = {'name': old_cl.name, 'category': old_cl.category, 'description': old_cl.description}
            cl = serializer.save(last_modified_by=self.request.user)
            after_val = {'name': cl.name, 'category': cl.category, 'description': cl.description}
            self.log_audit('updated', cl, before_val=before_val, after_val=after_val)
        except Exception as e:
            logger.error(f'Error in ChecklistRepositoryViewSet.perform_update: {e}')
            raise e
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)
    def log_audit(self, action_name, checklist, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=checklist.id, object_repr=checklist.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistRepositoryViewSet: {e}')

class ChecklistRepositoryArchiveAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ChecklistRepositorySerializer
    queryset = ChecklistRepository.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_strict = True
    def log_audit(self, action_name, checklist, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=checklist.id, object_repr=checklist.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistRepositoryViewSet: {e}')
    def archive(self, request, pk=None):
        try:
            cl = self.get_object()
            if not cl.is_active:
                return Response({'detail': 'Already archived'}, status=status.HTTP_400_BAD_REQUEST)
            cl.is_active = False
            cl.last_modified_by = request.user
            cl.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            self.log_audit('archived', cl)
            return Response({'status': 'archived'})
        except Exception as e:
            logger.error(f'Error in ChecklistRepositoryViewSet.archive: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.archive(request, *args, **kwargs)

class ChecklistRepositoryReactivateAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ChecklistRepositorySerializer
    queryset = ChecklistRepository.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_strict = True
    def log_audit(self, action_name, checklist, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=checklist.id, object_repr=checklist.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistRepositoryViewSet: {e}')
    def reactivate(self, request, pk=None):
        try:
            cl = self.get_object()
            if cl.is_active:
                return Response({'detail': 'Already active'}, status=status.HTTP_400_BAD_REQUEST)
            cl.is_active = True
            cl.last_modified_by = request.user
            cl.save(update_fields=['is_active', 'last_modified_by', 'updated_at'])
            self.log_audit('reactivated', cl)
            return Response({'status': 'reactivated'})
        except Exception as e:
            logger.error(f'Error in ChecklistRepositoryViewSet.reactivate: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reactivate(request, *args, **kwargs)

class ChecklistRepositoryActivityHistoryAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ChecklistRepositorySerializer
    queryset = ChecklistRepository.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_strict = True
    def log_audit(self, action_name, checklist, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=checklist.id, object_repr=checklist.name, before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistRepositoryViewSet: {e}')
    def activity_history(self, request, pk=None):
        try:
            cl = self.get_object()
            logs = AuditEntry.objects.filter(company=request.user.company, object_type='ChecklistRepository', object_id=cl.id).order_by('-timestamp')
            history = []
            for log in logs:
                history.append({'id': log.id, 'action': log.action, 'actor_name': log.actor.full_name if log.actor else 'System', 'timestamp': log.timestamp, 'before_value': log.before_value, 'after_value': log.after_value})
            return Response(history)
        except Exception as e:
            logger.error(f'Error in ChecklistRepositoryViewSet.activity_history: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.activity_history(request, *args, **kwargs)


class ChecklistTemplateItemListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = ChecklistTemplateItemSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_field = 'checklist__branch_id'
    branch_scope_strict = True
    def get_queryset(self):
        qs = ChecklistTemplateItem.objects.filter(company=self.request.user.company)
        qs = self.filter_queryset_by_branch(qs)
        checklist_id = self.request.query_params.get('checklist')
        if checklist_id:
            qs = qs.filter(checklist_id=checklist_id)
        return qs.order_by('order', 'created_at')
    def perform_create(self, serializer):
        try:
            item = serializer.save(company=self.request.user.company, created_by=self.request.user, last_modified_by=self.request.user)
            self.log_audit('added_item', item, after_val={'content': item.content, 'order': item.order})
        except Exception as e:
            logger.error(f'Error in ChecklistTemplateItemViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def log_audit(self, action_name, item, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=item.checklist.id, object_repr=f'Item: {item.content}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistTemplateItemViewSet: {e}')

class ChecklistTemplateItemDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ChecklistTemplateItemSerializer
    queryset = ChecklistTemplateItem.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_field = 'checklist__branch_id'
    branch_scope_strict = True
    def perform_update(self, serializer):
        try:
            old_item = self.get_object()
            before_val = {'content': old_item.content, 'order': old_item.order}
            item = serializer.save(last_modified_by=self.request.user)
            after_val = {'content': item.content, 'order': item.order}
            self.log_audit('updated_item', item, before_val=before_val, after_val=after_val)
        except Exception as e:
            logger.error(f'Error in ChecklistTemplateItemViewSet.perform_update: {e}')
            raise e
    def perform_destroy(self, instance):
        try:
            checklist = instance.checklist
            if checklist.template_items.count() <= 1:
                raise serializers.ValidationError({'detail': 'Cannot delete the last item. A checklist must contain at least one item.'})
            self.log_audit('deleted_item', instance, before_val={'content': instance.content})
            instance.delete()
        except Exception as e:
            logger.error(f'Error in ChecklistTemplateItemViewSet.perform_destroy: {e}')
            raise e
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)
    def log_audit(self, action_name, item, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=item.checklist.id, object_repr=f'Item: {item.content}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistTemplateItemViewSet: {e}')

class ChecklistTemplateItemReorderAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ChecklistTemplateItemSerializer
    queryset = ChecklistTemplateItem.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'checklists'
    branch_scope_field = 'checklist__branch_id'
    branch_scope_strict = True
    def log_audit(self, action_name, item, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='ChecklistRepository', object_id=item.checklist.id, object_repr=f'Item: {item.content}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit ChecklistTemplateItemViewSet: {e}')
    def reorder(self, request):
        try:
            checklist_id = request.data.get('checklist_id')
            item_ids = request.data.get('item_ids', [])
            if not checklist_id or not item_ids:
                return Response({'detail': 'checklist_id and item_ids are required'}, status=status.HTTP_400_BAD_REQUEST)
            items = list(ChecklistTemplateItem.objects.filter(company=request.user.company, checklist_id=checklist_id, id__in=item_ids))
            items_by_id = {str(item.id): item for item in items}
            updated_items = []
            for index, item_id in enumerate(item_ids):
                if item_id in items_by_id:
                    item = items_by_id[item_id]
                    item.order = index
                    item.last_modified_by = request.user
                    updated_items.append(item)
            ChecklistTemplateItem.objects.bulk_update(updated_items, ['order', 'last_modified_by'])
            AuditEntry.objects.create(company=request.user.company, actor=request.user, action='reordered_items', object_type='ChecklistRepository', object_id=checklist_id, object_repr=f'Checklist {checklist_id} Items', after_value={'item_ids': item_ids})
            return Response({'status': 'reordered'})
        except Exception as e:
            logger.error(f'Error in ChecklistTemplateItemViewSet.reorder: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reorder(request, *args, **kwargs)

class WorkflowBulkUploadAPIView(BranchScopedMixin, generics.GenericAPIView):
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'workflows'
    branch_scope_strict = True
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, *args, **kwargs):
        file_obj = request.FILES.get('file')
        if not file_obj:
            return Response({'detail': 'No file uploaded.'}, status=status.HTTP_400_BAD_REQUEST)

        # --- File-type detection: support both CSV and Excel uploads ---
        file_name = (file_obj.name or '').lower()
        content_type = (file_obj.content_type or '').lower()

        is_csv = (
            file_name.endswith('.csv')
            or 'text/csv' in content_type
            or 'text/plain' in content_type
        )
        is_excel = (
            file_name.endswith(('.xlsx', '.xls'))
            or 'spreadsheetml' in content_type
            or 'ms-excel' in content_type
        )

        if not is_csv and not is_excel:
            return Response(
                {
                    'detail': (
                        'Unsupported file format. '
                        'Please upload a ".csv" or ".xlsx" file. '
                        'Use the "Download Sample CSV" button to get the correct template.'
                    )
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        from zitrflow_backend.bulk_upload import bulk_error_response, normalize_dataframe_columns

        try:
            if is_csv:
                df = pd.read_csv(file_obj)
            else:
                # Explicitly specify the engine so pandas does not have to guess
                df = pd.read_excel(file_obj, engine='openpyxl')
            df = normalize_dataframe_columns(df)
        except Exception as e:
            file_type_label = 'CSV' if is_csv else 'Excel'
            return Response(
                {
                    'detail': (
                        f'Could not read the uploaded {file_type_label} file. '
                        'Please make sure the file is not corrupted and matches the required format. '
                        'Use the "Download Sample CSV" button to get the correct template. '
                        f'(Technical detail: {str(e)})'
                    ),
                    'errors': [f'Could not read {file_type_label} file: {str(e)}'],
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        expected_columns = ['Workflow Name', 'Stage Name', 'Stage Order', 'Task Name', 'Estimated Hours', 'Priority', 'Is Mandatory']
        missing_cols = [col for col in expected_columns if col not in df.columns]
        if missing_cols:
            return Response(
                {
                    'detail': (
                        f'Missing required columns: {", ".join(missing_cols)}. '
                        f'Your file must have exactly these columns: {", ".join(expected_columns)}. '
                        'Use the "Download Sample CSV" button to get the correct template.'
                    ),
                    'errors': [
                        f'Missing required columns: {", ".join(missing_cols)}.',
                        f'Expected: {", ".join(expected_columns)}.',
                    ],
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        df = df.fillna('')
        company = request.user.company
        user = request.user
        branch_kwargs = self.branch_create_kwargs()
        row_errors = []

        # Light row validation before writes (Excel row = index + 2 with header)
        for index, row in df.iterrows():
            row_num = int(index) + 2
            wf_name_str = str(row.get('Workflow Name', '')).strip()
            stage_name_str = str(row.get('Stage Name', '')).strip()
            task_name_str = str(row.get('Task Name', '')).strip()
            if not wf_name_str:
                row_errors.append(f'Row {row_num}: Workflow Name is required.')
            if not stage_name_str:
                row_errors.append(f'Row {row_num}: Stage Name is required.')
            if not task_name_str:
                row_errors.append(f'Row {row_num}: Task Name is required.')
            try:
                int(row.get('Stage Order'))
            except (TypeError, ValueError):
                # blank/invalid order defaults to 0 later — only flag clearly bad non-empty values
                order_raw = str(row.get('Stage Order', '')).strip()
                if order_raw:
                    row_errors.append(f'Row {row_num}: Stage Order must be a number (got "{order_raw}").')

        if row_errors:
            return bulk_error_response(row_errors)

        try:
            with transaction.atomic():
                workflows_created = 0
                stages_created = 0
                tasks_created = 0

                for wf_name, wf_group in df.groupby('Workflow Name'):
                    wf_name_str = str(wf_name).strip()
                    if not wf_name_str: continue
                    
                    wf, created = WorkflowTemplate.objects.get_or_create(
                        company=company, name=wf_name_str,
                        defaults={'created_by': user, 'last_modified_by': user, **branch_kwargs}
                    )
                    if created: workflows_created += 1

                    for stage_name, stage_group in wf_group.groupby('Stage Name'):
                        stage_name_str = str(stage_name).strip()
                        if not stage_name_str: continue
                        
                        try: stage_order = int(stage_group['Stage Order'].iloc[0])
                        except ValueError: stage_order = 0

                        stage, st_created = StageDefinition.objects.get_or_create(
                            company=company, name=stage_name_str,
                            defaults={'order': stage_order, 'created_by': user, 'last_modified_by': user, **branch_kwargs}
                        )
                        if st_created: stages_created += 1

                        WorkflowStage.objects.get_or_create(workflow=wf, stage=stage, defaults={'order': stage_order})

                        for _, row in stage_group.iterrows():
                            task_name_str = str(row['Task Name']).strip()
                            if not task_name_str: continue
                            
                            try: est_hours = float(row['Estimated Hours'])
                            except ValueError: est_hours = 0.0
                                
                            priority = str(row['Priority']).strip().lower()
                            if priority not in ['low', 'medium', 'high', 'critical']: priority = 'medium'
                                
                            is_mandatory = str(row['Is Mandatory']).strip().lower() in ['true', '1', 'yes', 'y']
                            
                            task, t_created = PredefinedTask.objects.get_or_create(
                                company=company, stage=stage, name=task_name_str,
                                defaults={'estimated_hours': est_hours, 'priority': priority, 'is_mandatory': is_mandatory, 'created_by': user, 'last_modified_by': user}
                            )
                            if t_created: tasks_created += 1

            return Response({'status': 'success', 'message': f'Successfully created {workflows_created} workflows, {stages_created} stages, and {tasks_created} tasks.', 'status_code': status.HTTP_201_CREATED}, status=status.HTTP_201_CREATED)
        except Exception as e:
            logger.exception('Error during workflow bulk upload')
            return Response(
                {
                    'detail': 'Import failed while saving workflows.',
                    'errors': [f'Unexpected error during save: {str(e)}'],
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
