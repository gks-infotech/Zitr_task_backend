"""
FollowUp views — full BRD v4.1 implementation.

Actions implemented:
  assign              POST  /{id}/assign/
  reassign            POST  /{id}/reassign/
  update_status       POST  /{id}/update_status/
  complete            POST  /{id}/complete/
  cancel              POST  /{id}/cancel/
  activity_history    GET   /{id}/activity_history/
  trigger_recurring   POST  /trigger-recurring/   (admin only)
"""
import logging
from http.client import responses as HTTP_STATUS_CODES

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.utils import timezone

from apps.comments.models import Comment

from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.activity_log.models import AuditEntry
from apps.projects.selectors import scope_follow_ups_to_user
from apps.tenancy.branch_scope import apply_branch_scope, default_branch_for_create, require_branch_for_create
from zitrflow_backend.csv_params import apply_id_in_filter, apply_text_multi_filter
from apps.tenancy.mixins import BranchScopedMixin
from apps.tenancy.permissions import ErpResourcePermission
from apps.time_logs.models import TimeCategory, TimeLog
from apps.users.models import User

from .models import FollowUp, FollowUpStatus
from .serializers import FollowUpListSerializer, FollowUpOptionSerializer, FollowUpSerializer

logger = logging.getLogger(__name__)


class FollowUpAccessMixin:
    """Company + project-membership scoping for FollowUp querysets."""

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if getattr(user, 'company_id', None):
            qs = qs.filter(company=user.company)
        return scope_follow_ups_to_user(qs, user)


class FollowUpListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = FollowUpSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return FollowUpListSerializer
        return FollowUpSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['include_recurrence'] = self.request.query_params.get('include_recurrence') == 'true'
        ctx['include_history'] = self.request.query_params.get('include_history') == 'true'
        return ctx

    def get_queryset(self):
        user = self.request.user
        qs = FollowUp.objects.filter(company=user.company).select_related(
            'assignee', 'created_by', 'last_modified_by', 'completed_by', 'content_type', 'follow_up_type',
        )
        if self.request.method == 'GET' and self.request.query_params.get('include_recurrence') == 'true':
            qs = qs.select_related('recurrence_rule')
        fu_ct = ContentType.objects.get_for_model(FollowUp)
        latest_remark_sq = (
            Comment.objects.filter(
                content_type=fu_ct,
                object_id=OuterRef('pk'),
                is_deleted=False,
            )
            .order_by('-created_at')
            .values('body')[:1]
        )
        qs = qs.annotate(_latest_remark=Subquery(latest_remark_sq))
        qs = scope_follow_ups_to_user(qs, user)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(title__icontains=search) | Q(follow_up_code__icontains=search) | Q(assignee__full_name__icontains=search))
            
        status_f = self.request.query_params.get('status')
        status_in = self.request.query_params.get('status_in')
        if status_in:
            statuses = [s.strip() for s in status_in.split(',') if s.strip()]
            qs = qs.filter(status__in=statuses)
        elif status_f:
            statuses = [s.strip() for s in status_f.split(',') if s.strip()]
            qs = qs.filter(status__in=statuses)
            
        priority_f = self.request.query_params.get('priority')
        priority_in = self.request.query_params.get('priority_in')
        if priority_in:
            priorities = [p.strip() for p in priority_in.split(',') if p.strip()]
            qs = qs.filter(priority__in=priorities)
        elif priority_f:
            qs = qs.filter(priority=priority_f)
            
        qs = apply_id_in_filter(qs, 'assignee_id', self.request.query_params.get('assignee'))

        assignee_name = self.request.query_params.get('assignee_name')
        if assignee_name:
            qs = apply_text_multi_filter(qs, 'assignee__full_name', assignee_name)
            
        due_from = self.request.query_params.get('due_from') or self.request.query_params.get('due_date_after')
        if due_from:
            qs = qs.filter(due_date__gte=due_from)
            
        due_to = self.request.query_params.get('due_to') or self.request.query_params.get('due_date_before')
        if due_to:
            qs = qs.filter(due_date__lte=due_to)
            
        linked_type = self.request.query_params.get('linked_object_type')
        if linked_type:
            qs = qs.filter(linked_object_type=linked_type)
            
        overdue_f = self.request.query_params.get('overdue')
        if overdue_f == 'true':
            qs = qs.filter(due_date__lt=timezone.now().date()).exclude(status__in=[FollowUpStatus.COMPLETED, FollowUpStatus.CANCELLED])
            
        qs = apply_branch_scope(qs, self.request)
        
        # Ordering support
        ordering = self.request.query_params.get('ordering', '-created_at')
        if ordering:
            qs = qs.order_by(*ordering.split(','))
            
        return qs
    def perform_create(self, serializer):
        try:
            user = self.request.user
            kwargs = {'company': user.company, 'created_by': user, 'last_modified_by': user, 'status': FollowUpStatus.PENDING}
            branch = require_branch_for_create(self.request)
            if branch is not None:
                kwargs['branch'] = branch
            fu = serializer.save(**kwargs)
            self._log('created', fu, after_val={'title': fu.title, 'priority': fu.priority, 'due_date': str(fu.due_date), 'assignee': fu.assignee.full_name if fu.assignee else None, 'status': fu.status})
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')

    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id

    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')


class FollowUpOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal follow-up rows for dropdowns / filter facets."""
    serializer_class = FollowUpOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'followups'
    pagination_class = None

    def get_queryset(self):
        user = self.request.user
        qs = FollowUp.objects.filter(company=user.company).select_related('assignee')
        qs = scope_follow_ups_to_user(qs, user)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(title__icontains=search) | Q(follow_up_code__icontains=search))
        qs = apply_branch_scope(qs, self.request)
        return qs.only(
            'id', 'follow_up_code', 'title', 'status', 'priority',
            'assignee_id', 'due_date', 'company_id', 'branch_id', 'created_at',
        ).order_by('-created_at')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
            status=status.HTTP_200_OK,
        )


class FollowUpDetailAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.select_related(
        'assignee', 'created_by', 'last_modified_by', 'completed_by', 'content_type', 'follow_up_type',
    )
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'

    def get_queryset(self):
        qs = super().get_queryset()
        fu_ct = ContentType.objects.get_for_model(FollowUp)
        latest_remark_sq = (
            Comment.objects.filter(
                content_type=fu_ct,
                object_id=OuterRef('pk'),
                is_deleted=False,
            )
            .order_by('-created_at')
            .values('body')[:1]
        )
        return qs.annotate(_latest_remark=Subquery(latest_remark_sq))

    def perform_update(self, serializer):
        try:
            old = self.get_object()
            before = {'title': old.title, 'description': old.description, 'priority': old.priority, 'due_date': str(old.due_date), 'status': old.status, 'assignee': old.assignee.full_name if old.assignee_id else None}
            if old.status == FollowUpStatus.COMPLETED and (not self._is_manager_or_admin()):
                raise PermissionDenied('Completed follow-ups can only be edited by managers or admins.')
            fu = serializer.save(last_modified_by=self.request.user)
            after = {'title': fu.title, 'description': fu.description, 'priority': fu.priority, 'due_date': str(fu.due_date), 'status': fu.status, 'assignee': fu.assignee.full_name if fu.assignee_id else None}
            self._log('updated', fu, before_val=before, after_val=after)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.perform_update: {e}')
            raise e
    def perform_destroy(self, instance, delete_scope='this', start_date=None, end_date=None):
        try:
            from .services import delete_follow_up_with_scope
            if instance.status == FollowUpStatus.COMPLETED:
                raise ValidationError('Completed follow-ups cannot be deleted.')
            self._log(
                'deleted',
                instance,
                before_val={
                    'title': instance.title,
                    'status': instance.status,
                    'follow_up_code': instance.follow_up_code,
                    'delete_scope': delete_scope,
                    'start_date': start_date,
                    'end_date': end_date,
                    'parent_series_id': str(instance.parent_series_id) if instance.parent_series_id else None,
                },
            )
            return delete_follow_up_with_scope(
                instance,
                scope=delete_scope,
                start_date=start_date,
                end_date=end_date,
            )
        except ValueError as e:
            raise ValidationError(str(e)) from e
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.perform_destroy: {e}')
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
        try:
            instance = self.get_object()
            # Prefer query param (DELETE body is unreliable across clients).
            data = getattr(request, 'data', {}) or {}
            delete_scope = (
                request.query_params.get('delete_scope')
                or data.get('delete_scope')
                or 'this'
            )
            start_date = request.query_params.get('start_date') or data.get('start_date')
            end_date = request.query_params.get('end_date') or data.get('end_date')
            result = self.perform_destroy(
                instance,
                delete_scope=delete_scope,
                start_date=start_date,
                end_date=end_date,
            )
            deleted = (result or {}).get('deleted', 1)
            scope = (result or {}).get('scope', delete_scope)
            if scope == 'this':
                message = 'Follow-up deleted successfully.'
            elif scope == 'this_and_following':
                message = f'Deleted this and following follow-ups ({deleted}).'
            elif scope == 'custom_date_range':
                message = f'Deleted {deleted} follow-up(s) in the selected date range.'
            else:
                message = f'Deleted all follow-ups in the series ({deleted}).'
            return Response(
                {
                    'status': 'success',
                    'message': message,
                    'deleted': deleted,
                    'delete_scope': scope,
                    'status_code': status.HTTP_200_OK,
                },
                status=status.HTTP_200_OK,
            )
        except ValidationError as e:
            detail = getattr(e, 'detail', str(e))
            if isinstance(detail, (list, dict)):
                message = detail if isinstance(detail, str) else (
                    detail[0] if isinstance(detail, list) else next(iter(detail.values()))[0]
                )
            else:
                message = str(detail)
            return Response(
                {'status': 'failed', 'message': str(message), 'detail': str(message), 'status_code': status.HTTP_400_BAD_REQUEST},
                status=status.HTTP_400_BAD_REQUEST,
            )
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')

class FollowUpAssignAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def assign(self, request, pk=None):
        try:
            fu = self.get_object()
            assignee_id = request.data.get('assignee_id')
            if not assignee_id:
                return Response({'detail': 'assignee_id is required.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                new_assignee = User.objects.get(id=assignee_id, company=request.user.company, is_active=True)
            except User.DoesNotExist:
                return Response({'detail': 'User not found or inactive.'}, status=status.HTTP_404_NOT_FOUND)
            old_assignee_name = fu.assignee.full_name if fu.assignee_id else None
            fu.assignee = new_assignee
            fu.last_modified_by = request.user
            fu.save(update_fields=['assignee', 'last_modified_by', 'updated_at'])
            self._log('assigned', fu, before_val={'assignee': old_assignee_name}, after_val={'assignee': new_assignee.full_name})
            return Response(FollowUpSerializer(fu).data)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.assign: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.assign(request, *args, **kwargs)

class FollowUpReassignAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def reassign(self, request, pk=None):
        try:
            fu = self.get_object()
            if not self._can_mutate(fu):
                return Response({'detail': 'You do not have permission to reassign this follow-up.'}, status=status.HTTP_403_FORBIDDEN)
            assignee_id = request.data.get('assignee_id')
            if not assignee_id:
                return Response({'detail': 'assignee_id is required.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                new_assignee = User.objects.get(id=assignee_id, company=request.user.company, is_active=True)
            except User.DoesNotExist:
                return Response({'detail': 'User not found or inactive.'}, status=status.HTTP_404_NOT_FOUND)
            old_assignee_name = fu.assignee.full_name if fu.assignee_id else None
            fu.assignee = new_assignee
            fu.last_modified_by = request.user
            fu.save(update_fields=['assignee', 'last_modified_by', 'updated_at'])
            self._log('reassigned', fu, before_val={'assignee': old_assignee_name}, after_val={'assignee': new_assignee.full_name})
            return Response(FollowUpSerializer(fu).data)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.reassign: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reassign(request, *args, **kwargs)

class FollowUpUpdateStatusAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def update_status(self, request, pk=None):
        try:
            fu = self.get_object()
            if not self._can_mutate(fu):
                return Response({'detail': 'You do not have permission to update this follow-up.'}, status=status.HTTP_403_FORBIDDEN)
            new_status = request.data.get('status')
            valid_statuses = [s[0] for s in FollowUpStatus.choices]
            if new_status not in valid_statuses:
                return Response({'detail': f'Invalid status. Choose from: {valid_statuses}'}, status=status.HTTP_400_BAD_REQUEST)
            if fu.status == FollowUpStatus.COMPLETED and (not self._is_manager_or_admin()):
                return Response({'detail': 'Cannot change status of a completed follow-up.'}, status=status.HTTP_403_FORBIDDEN)
            if fu.status == FollowUpStatus.CANCELLED:
                return Response({'detail': 'Cannot change status of a cancelled follow-up.'}, status=status.HTTP_400_BAD_REQUEST)
            if new_status == FollowUpStatus.RESCHEDULED:
                rescheduled_date = request.data.get('rescheduled_date')
                reschedule_comment = request.data.get('reschedule_comment', '').strip()
                if not rescheduled_date:
                    return Response({'detail': 'rescheduled_date is required for Rescheduled status.'}, status=status.HTTP_400_BAD_REQUEST)
                if not reschedule_comment:
                    return Response({'detail': 'reschedule_comment is required for Rescheduled status.'}, status=status.HTTP_400_BAD_REQUEST)
                history_entry = {'old_date': str(fu.due_date), 'new_date': rescheduled_date, 'reason': reschedule_comment, 'rescheduled_by': request.user.full_name, 'timestamp': timezone.now().isoformat()}
                history = fu.reschedule_history or []
                history.append(history_entry)
                old_status = fu.status
                fu.status = new_status
                fu.rescheduled_date = rescheduled_date
                fu.reschedule_comment = reschedule_comment
                fu.reschedule_count = fu.reschedule_count + 1
                fu.reschedule_history = history
                fu.due_date = rescheduled_date
                fu.last_modified_by = request.user
                fu.save()
                self._log('rescheduled', fu, before_val={'status': old_status, 'due_date': history_entry['old_date']}, after_val={'status': new_status, 'due_date': rescheduled_date, 'reason': reschedule_comment})
            elif new_status == FollowUpStatus.CANCELLED:
                cancellation_reason = request.data.get('cancellation_reason', '').strip()
                if not cancellation_reason:
                    return Response({'detail': 'cancellation_reason is required when cancelling.'}, status=status.HTTP_400_BAD_REQUEST)
                old_status = fu.status
                fu.status = new_status
                fu.cancellation_reason = cancellation_reason
                fu.last_modified_by = request.user
                fu.save()
                self._log('cancelled', fu, before_val={'status': old_status}, after_val={'status': new_status, 'reason': cancellation_reason})
            elif new_status == FollowUpStatus.COMPLETED:
                completion_notes = request.data.get('completion_notes', '').strip()
                old_status = fu.status
                fu.status = new_status
                fu.completion_notes = completion_notes
                fu.completed_by = request.user
                fu.completed_date = timezone.now()
                fu.last_modified_by = request.user
                fu.save()
                self._log('completed', fu, before_val={'status': old_status}, after_val={'status': new_status, 'completion_notes': completion_notes, 'completed_by': request.user.full_name, 'completed_date': fu.completed_date.isoformat()})
            else:
                old_status = fu.status
                fu.status = new_status
                fu.last_modified_by = request.user
                fu.save(update_fields=['status', 'last_modified_by', 'updated_at'])
                self._log('status_updated', fu, before_val={'status': old_status}, after_val={'status': new_status})
            return Response(FollowUpSerializer(fu).data)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.update_status: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.update_status(request, *args, **kwargs)

class FollowUpSaveProgressAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def save_progress(self, request, pk=None):
        try:
            fu = self.get_object()
            if not self._can_mutate(fu):
                return Response({'detail': 'You do not have permission to update progress on this follow-up.'}, status=status.HTTP_403_FORBIDDEN)
            if fu.status in (FollowUpStatus.COMPLETED, FollowUpStatus.CANCELLED):
                return Response({'detail': 'Cannot update progress on a completed or cancelled follow-up.'}, status=status.HTTP_400_BAD_REQUEST)

            new_status = request.data.get('status')
            completion_percentage = request.data.get('completion_percentage')
            hours_spent = request.data.get('hours_spent')
            notes = request.data.get('notes', '')

            old_status = fu.status
            old_pct = float(fu.completion_percentage or 0)

            # ── Minimum progress guard: never allow progress to go backwards ──
            if completion_percentage is not None and new_status != FollowUpStatus.CANCELLED:
                new_pct = float(completion_percentage)
                if new_pct < old_pct:
                    return Response(
                        {'detail': f'Progress cannot be reduced below the saved value of {old_pct:.0f}%.'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Derive status from % when not cancelling / rescheduling
            if new_status == FollowUpStatus.CANCELLED:
                pass
            elif new_status == FollowUpStatus.RESCHEDULED:
                pass
            elif completion_percentage is not None:
                pct = float(completion_percentage)
                if pct <= 0:
                    new_status = FollowUpStatus.PENDING
                elif pct >= 100:
                    new_status = FollowUpStatus.COMPLETED
                    completion_percentage = 100
                else:
                    new_status = FollowUpStatus.IN_PROGRESS

            # Resolve project context (optional for standalone follow-ups)
            stage_name = None
            project_val = None
            if fu.content_object and hasattr(fu.content_object, 'stage') and getattr(fu.content_object, 'stage', None):
                stage_name = fu.content_object.stage.name
            elif fu.content_object and hasattr(fu.content_object, 'task') and getattr(fu.content_object, 'task', None) and getattr(fu.content_object.task, 'stage', None):
                stage_name = fu.content_object.task.stage.name
            if fu.content_object and hasattr(fu.content_object, 'project'):
                project_val = fu.content_object.project
            elif fu.content_object and hasattr(fu.content_object, 'task') and getattr(fu.content_object, 'task', None):
                project_val = fu.content_object.task.project
            elif fu.linked_object_type == 'project' and fu.content_object:
                project_val = fu.content_object

            # Hours required for active progress updates when a project is linked
            NON_PROGRESS_STATUSES_FU = {FollowUpStatus.CANCELLED, FollowUpStatus.RESCHEDULED}
            progress_changed = (
                completion_percentage is not None and
                float(completion_percentage) != old_pct
            )
            hours_required = project_val is not None and (
                (new_status not in NON_PROGRESS_STATUSES_FU) or progress_changed
            )

            if hours_spent not in (None, ''):
                try:
                    if float(hours_spent) < 0:
                        return Response(
                            {'detail': 'Hours cannot be negative.', 'hours_spent': ['Hours cannot be negative.']},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                except (TypeError, ValueError):
                    return Response(
                        {'detail': 'Hours Spent Today must be a valid number.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            if hours_required and (not hours_spent or float(hours_spent) <= 0):
                return Response(
                    {'detail': 'Hours Spent Today is required when updating progress.'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Log time BEFORE flipping to completed/cancelled so the entry is accepted.
                # Standalone follow-ups (no project link) may still log hours with project=None.
                if hours_spent and float(hours_spent) > 0:
                    TimeLog.objects.create(
                        company=self.request.user.company,
                        user=self.request.user,
                        branch=getattr(fu, 'branch', None) or getattr(self.request.user, 'branch', None),
                        content_type=ContentType.objects.get_for_model(FollowUp),
                        object_id=fu.id,
                        project=project_val,
                        hours_spent=hours_spent,
                        date_of_work=timezone.now().date(),
                        category=TimeCategory.FOLLOWUP_TIME,
                        notes=notes,
                        task_status_at_log=new_status or fu.status,
                        stage=stage_name,
                        completion_percentage_at_log=completion_percentage if completion_percentage is not None else fu.completion_percentage,
                    )

                if new_status:
                    if new_status == FollowUpStatus.COMPLETED:
                        fu.completed_by = request.user
                        fu.completed_date = timezone.now()
                        fu.completion_notes = request.data.get('completion_notes', fu.completion_notes)
                        if completion_percentage is None:
                            completion_percentage = 100
                    elif new_status == FollowUpStatus.CANCELLED:
                        cancellation_reason = request.data.get('cancellation_reason', '').strip()
                        if not cancellation_reason:
                            return Response({'detail': 'cancellation_reason is required when cancelling.'}, status=status.HTTP_400_BAD_REQUEST)
                        fu.cancellation_reason = cancellation_reason
                    elif new_status == FollowUpStatus.RESCHEDULED:
                        rescheduled_date = request.data.get('rescheduled_date')
                        reschedule_comment = request.data.get('reschedule_comment', '').strip()
                        if not rescheduled_date or not reschedule_comment:
                            return Response({'detail': 'rescheduled_date and reschedule_comment are required for Rescheduled status.'}, status=status.HTTP_400_BAD_REQUEST)
                        history_entry = {'old_date': str(fu.due_date), 'new_date': rescheduled_date, 'reason': reschedule_comment, 'rescheduled_by': request.user.full_name, 'timestamp': timezone.now().isoformat()}
                        history = fu.reschedule_history or []
                        history.append(history_entry)
                        fu.rescheduled_date = rescheduled_date
                        fu.reschedule_comment = reschedule_comment
                        fu.reschedule_count = fu.reschedule_count + 1
                        fu.reschedule_history = history
                        fu.due_date = rescheduled_date
                    fu.status = new_status
                if completion_percentage is not None and new_status != FollowUpStatus.CANCELLED:
                    fu.completion_percentage = completion_percentage
                fu.last_modified_by = request.user
                fu.save()

                after_val = {
                    'status': fu.status,
                    'completion_percentage': float(fu.completion_percentage or 0),
                }
                if hours_spent and float(hours_spent) > 0:
                    after_val['hours_spent'] = float(hours_spent)
                if notes:
                    after_val['notes'] = notes
                if fu.status == FollowUpStatus.CANCELLED:
                    after_val['cancellation_reason'] = fu.cancellation_reason
                if fu.status == FollowUpStatus.COMPLETED:
                    after_val['completion_notes'] = fu.completion_notes

                self._log(
                    'progress_updated' if old_status == fu.status else 'status_updated',
                    fu,
                    before_val={'status': old_status, 'completion_percentage': old_pct},
                    after_val=after_val,
                )

            return Response({'status': 'progress saved', 'follow_up': FollowUpSerializer(fu).data})
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.save_progress: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.save_progress(request, *args, **kwargs)

class FollowUpCompleteAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def complete(self, request, pk=None):
        try:
            fu = self.get_object()
            if not self._can_mutate(fu):
                return Response({'detail': 'You do not have permission to complete this follow-up.'}, status=status.HTTP_403_FORBIDDEN)
            if fu.status == FollowUpStatus.COMPLETED:
                return Response({'detail': 'Follow-up is already completed.'}, status=status.HTTP_400_BAD_REQUEST)
            if fu.status == FollowUpStatus.CANCELLED:
                return Response({'detail': 'Cannot complete a cancelled follow-up.'}, status=status.HTTP_400_BAD_REQUEST)
            completion_notes = request.data.get('completion_notes', '').strip()
            old_status = fu.status
            fu.status = FollowUpStatus.COMPLETED
            fu.completion_notes = completion_notes
            fu.completed_by = request.user
            fu.completed_date = timezone.now()
            fu.last_modified_by = request.user
            fu.save()
            self._log('completed', fu, before_val={'status': old_status}, after_val={'status': FollowUpStatus.COMPLETED, 'completion_notes': completion_notes, 'completed_by': request.user.full_name, 'completed_date': fu.completed_date.isoformat()})
            return Response(FollowUpSerializer(fu).data)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.complete: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.complete(request, *args, **kwargs)

class FollowUpCancelAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def cancel(self, request, pk=None):
        try:
            fu = self.get_object()
            if not self._can_mutate(fu):
                return Response({'detail': 'You do not have permission to cancel this follow-up.'}, status=status.HTTP_403_FORBIDDEN)
            if fu.status == FollowUpStatus.CANCELLED:
                return Response({'detail': 'Follow-up is already cancelled.'}, status=status.HTTP_400_BAD_REQUEST)
            if fu.status == FollowUpStatus.COMPLETED:
                return Response({'detail': 'Cannot cancel a completed follow-up.'}, status=status.HTTP_400_BAD_REQUEST)
            cancellation_reason = request.data.get('cancellation_reason', '').strip()
            if not cancellation_reason:
                return Response({'detail': 'cancellation_reason is required.'}, status=status.HTTP_400_BAD_REQUEST)
            old_status = fu.status
            fu.status = FollowUpStatus.CANCELLED
            fu.cancellation_reason = cancellation_reason
            fu.last_modified_by = request.user
            fu.save()
            self._log('cancelled', fu, before_val={'status': old_status}, after_val={'status': FollowUpStatus.CANCELLED, 'reason': cancellation_reason})
            return Response(FollowUpSerializer(fu).data)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.cancel: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.cancel(request, *args, **kwargs)

class FollowUpActivityHistoryAPIView(FollowUpAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def activity_history(self, request, pk=None):
        try:
            fu = self.get_object()
            logs = AuditEntry.objects.filter(company=request.user.company, object_type='FollowUp', object_id=fu.id).order_by('created_at').select_related('actor')
            history = []
            for log in logs:
                history.append({'id': log.id, 'action': log.action, 'actor_name': log.actor.full_name if log.actor_id else 'System', 'actor_initials': log.actor.initials if log.actor_id else '?', 'timestamp': log.created_at, 'before_value': log.before_value, 'after_value': log.after_value})
            return Response(history)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.activity_history: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.activity_history(request, *args, **kwargs)

class FollowUpDashboardStatsAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = FollowUpSerializer
    queryset = FollowUp.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'
    def _is_manager_or_admin(self):
        role = self.request.user.role
        return role in ('admin', 'ceo', 'manager')
    def _can_mutate(self, follow_up):
        """Admin/manager can always mutate. Assignee can mutate their own."""
        user = self.request.user
        return self._is_manager_or_admin() or follow_up.assignee_id == user.id
    def _log(self, action_name, follow_up, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='FollowUp', object_id=follow_up.id, object_repr=f'[{follow_up.follow_up_code}] {follow_up.title}', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def dashboard_stats(self, request):
        try:
            user = request.user
            qs = scope_follow_ups_to_user(FollowUp.objects.filter(company=user.company), user)
            today = timezone.now().date()
            stats = {'total': qs.count(), 'pending': qs.filter(status=FollowUpStatus.PENDING).count(), 'in_progress': qs.filter(status=FollowUpStatus.IN_PROGRESS).count(), 'rescheduled': qs.filter(status=FollowUpStatus.RESCHEDULED).count(), 'completed': qs.filter(status=FollowUpStatus.COMPLETED).count(), 'cancelled': qs.filter(status=FollowUpStatus.CANCELLED).count(), 'overdue': qs.filter(due_date__lt=today).exclude(status__in=[FollowUpStatus.COMPLETED, FollowUpStatus.CANCELLED]).count()}
            return Response(stats)
        except Exception as e:
            logger.error(f'Error in FollowUpViewSet.dashboard_stats: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.dashboard_stats(request, *args, **kwargs)


class FollowUpTriggerRecurringAPIView(BranchScopedMixin, generics.GenericAPIView):
    """
    Admin-only endpoint to manually trigger recurring follow-up generation.
    Useful for:
      - Dev environments where Celery beat is not running
      - Testing that recurrence settings are working correctly
      - Catching up missed occurrences after downtime

    POST /api/v1/follow-ups/v1/follow-up-trigger-recurring/
    Response: { created: N, errors: N, date: 'YYYY-MM-DD' }
    """
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'followups'

    def post(self, request, *args, **kwargs):
        if request.user.role not in ('admin', 'ceo', 'manager'):
            return Response(
                {'detail': 'Only admins and managers can trigger recurring generation.'},
                status=status.HTTP_403_FORBIDDEN
            )
        try:
            from apps.tasks.tasks import spawn_due_recurring_tasks
            result = spawn_due_recurring_tasks.apply()
            return Response({
                'status': 'success',
                'message': 'Recurring follow-up generation triggered successfully.',
                'result': result.result,
            })
        except Exception as e:
            logger.error(f'Error triggering recurring follow-ups: {e}', exc_info=True)
            return Response(
                {'status': 'error', 'detail': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
