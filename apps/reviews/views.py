"""
Review views — BRD v4.1 full implementation.

Review Lifecycle:
  pending → under_review (when reviewer opens/starts)
  under_review → approved  (reviewer approves)
  under_review → rejected  (reviewer rejects)
  approved → closed        (reviewer closes)
  rejected → pending       (assignee resubmits revised work)

Actions:
  assign             POST /{id}/assign/
  reassign           POST /{id}/reassign/
  approve            POST /{id}/approve/
  reject             POST /{id}/reject/
  resubmit           POST /{id}/resubmit/
  close              POST /{id}/close/
  add_comment        POST /{id}/add_comment/
  comments           GET  /{id}/comments/
  activity_history   GET  /{id}/activity_history/
  revision_stats     GET  /{id}/revision_stats/
  my_reviews         GET  /my_reviews/
  pending_reviews    GET  /pending_reviews/
  dashboard_stats    GET  /dashboard_stats/
  quality_stats      GET  /quality_stats/
"""
import logging
from http.client import responses as HTTP_STATUS_CODES

from django.db.models import Avg, Count, Q
from django.utils import timezone

from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.activity_log.models import AuditEntry
from apps.notifications.models import Notification, NotificationType
from apps.projects.selectors import scope_reviews_to_user
from zitrflow_backend.csv_params import apply_id_in_filter, apply_text_multi_filter
from apps.tenancy.branch_scope import apply_branch_scope, default_branch_for_create
from apps.tenancy.mixins import BranchScopedMixin
from apps.tenancy.permissions import ErpResourcePermission
from apps.users.models import User

from .models import Review, ReviewComment, ReviewOutcome, ReviewStatus
from .serializers import (
    ReviewCommentSerializer, ReviewListSerializer, ReviewOptionSerializer, ReviewSerializer,
)

logger = logging.getLogger(__name__)


class ReviewAccessMixin:
    """Company + project-membership scoping for Review querysets."""

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        if getattr(user, 'company_id', None):
            qs = qs.filter(company=user.company)
        return scope_reviews_to_user(qs, user)

class ReviewListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    serializer_class = ReviewSerializer
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return ReviewListSerializer
        return ReviewSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['include_checklist'] = self.request.query_params.get('include_checklist') == 'true'
        return ctx

    def get_queryset(self):
        user = self.request.user
        qs = Review.objects.filter(company=user.company).select_related(
            'task', 'task__assignee', 'task__project', 'task__stage_instance',
            'subtask', 'subtask__task', 'subtask__task__assignee', 'subtask__task__project', 'subtask__task__stage_instance',
            'reviewer', 'review_requested_by', 'review_completed_by', 'closed_by'
        )
        if self.request.method == 'GET':
            qs = qs.annotate(annotated_comment_count=Count('comments', distinct=True))
        qs = scope_reviews_to_user(qs, user)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(review_code__icontains=search) | Q(task__title__icontains=search) | Q(reviewer__full_name__icontains=search))
        status_f = self.request.query_params.get('status') or self.request.query_params.get('review_status')
        if status_f:
            qs = qs.filter(status=status_f)
            
        status_in = self.request.query_params.get('status_in')
        if status_in:
            statuses = status_in.split(',')
            qs = qs.filter(status__in=statuses)
            
        outcome_f = self.request.query_params.get('outcome')
        if outcome_f:
            qs = qs.filter(outcome=outcome_f)
            
        qs = apply_id_in_filter(qs, 'reviewer_id', self.request.query_params.get('reviewer'))

        reviewer_name = self.request.query_params.get('reviewer_name')
        if reviewer_name:
            qs = apply_text_multi_filter(qs, 'reviewer__full_name', reviewer_name)
            
        task_f = self.request.query_params.get('task')
        if task_f:
            qs = qs.filter(task_id=task_f)
            
        qs = apply_branch_scope(qs, self.request)
        
        ordering = self.request.query_params.get('ordering')
        if ordering:
            qs = qs.order_by(ordering)
        else:
            qs = qs.order_by('-created_at')
            
        return qs
    def perform_create(self, serializer):
        try:
            user = self.request.user
            kwargs = {'company': user.company, 'review_requested_by': user, 'review_requested_date': timezone.now(), 'status': ReviewStatus.PENDING}
            task = serializer.validated_data.get('task')
            branch = default_branch_for_create(self.request)
            if branch is None and task is not None and getattr(task, 'branch_id', None):
                branch = task.branch
            if getattr(self.request, 'branch_filtering_enabled', False) and branch is None:
                from rest_framework.exceptions import PermissionDenied as DRFPermissionDenied
                raise DRFPermissionDenied(
                    'Select an organisation unit before creating records.'
                )
            if branch is not None:
                kwargs['branch'] = branch
            review = serializer.save(**kwargs)
            self._log('created', review, after_val={'status': review.status, 'round_number': review.round_number, 'work_item': self._work_item_name(review)})
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')

    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id

    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')

    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'


class ReviewOptionsAPIView(BranchScopedMixin, generics.ListAPIView):
    """Minimal review rows for dropdowns / filters."""
    serializer_class = ReviewOptionSerializer
    permission_classes = [IsAuthenticated]
    erp_resource = 'reviews'
    pagination_class = None

    def get_queryset(self):
        user = self.request.user
        qs = Review.objects.filter(company=user.company).select_related(
            'task', 'subtask', 'subtask__task', 'reviewer',
        )
        qs = scope_reviews_to_user(qs, user)
        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(review_code__icontains=search) | Q(task__title__icontains=search))
        status_f = self.request.query_params.get('status')
        if status_f:
            qs = qs.filter(status=status_f)
        qs = apply_branch_scope(qs, self.request)
        return qs.order_by('-created_at')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response(
            {'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]},
            status=status.HTTP_200_OK,
        )


class ReviewDetailAPIView(ReviewAccessMixin, BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def perform_update(self, serializer):
        try:
            old = self.get_object()
            if old.status == ReviewStatus.CLOSED:
                raise ValidationError('Closed reviews cannot be modified.')
            before = {'status': old.status, 'outcome': old.outcome, 'notes': old.notes}
            review = serializer.save()
            self._log('updated', review, before_val=before, after_val={'status': review.status, 'outcome': review.outcome, 'notes': review.notes})
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.perform_update: {e}')
            raise e
    def perform_destroy(self, instance):
        try:
            if instance.status in (ReviewStatus.APPROVED, ReviewStatus.CLOSED):
                raise ValidationError('Approved or closed reviews cannot be deleted.')
            self._log('deleted', instance, before_val={'status': instance.status, 'review_code': instance.review_code})
            instance.delete()
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.perform_destroy: {e}')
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
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'

class ReviewAssignAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def assign(self, request, pk=None):
        try:
            if not self._is_manager_or_admin():
                raise PermissionDenied('Only managers/admins can assign reviewers.')
            review = self.get_object()
            reviewer_id = request.data.get('reviewer_id')
            if not reviewer_id:
                return Response({'detail': 'reviewer_id is required.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                new_reviewer = User.objects.get(id=reviewer_id, company=request.user.company, is_active=True)
            except User.DoesNotExist:
                return Response({'detail': 'Active user not found.'}, status=status.HTTP_404_NOT_FOUND)
            if review.reviewer_id == new_reviewer.id:
                return Response({'detail': 'This reviewer is already assigned.'}, status=status.HTTP_400_BAD_REQUEST)
            old_name = review.reviewer.full_name if review.reviewer_id else 'Unassigned'
            review.reviewer = new_reviewer
            if review.status == ReviewStatus.PENDING:
                review.status = ReviewStatus.UNDER_REVIEW
            review.save(update_fields=['reviewer', 'status', 'updated_at'])
            self._log('reviewer_assigned', review, before_val={'reviewer': old_name}, after_val={'reviewer': new_reviewer.full_name})
            return Response(ReviewSerializer(review).data)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.assign: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.assign(request, *args, **kwargs)

class ReviewReassignAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def reassign(self, request, pk=None):
        try:
            if not self._is_manager_or_admin():
                raise PermissionDenied('Only managers/admins can reassign reviewers.')
            review = self.get_object()
            if review.status == ReviewStatus.CLOSED:
                return Response({'detail': 'Cannot reassign a closed review.'}, status=status.HTTP_400_BAD_REQUEST)
            reviewer_id = request.data.get('reviewer_id')
            if not reviewer_id:
                return Response({'detail': 'reviewer_id is required.'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                new_reviewer = User.objects.get(id=reviewer_id, company=request.user.company, is_active=True)
            except User.DoesNotExist:
                return Response({'detail': 'Active user not found.'}, status=status.HTTP_404_NOT_FOUND)
            old_name = review.reviewer.full_name if review.reviewer_id else 'Unassigned'
            review.reviewer = new_reviewer
            review.save(update_fields=['reviewer', 'updated_at'])
            self._log('reviewer_reassigned', review, before_val={'reviewer': old_name}, after_val={'reviewer': new_reviewer.full_name})
            return Response(ReviewSerializer(review).data)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.reassign: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reassign(request, *args, **kwargs)

class ReviewApproveAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def approve(self, request, pk=None):
        try:
            review = self.get_object()
            if not (self._is_assigned_reviewer(review) or self._is_manager_or_admin()):
                raise PermissionDenied('Only the assigned reviewer can approve work.')
            if review.status == ReviewStatus.APPROVED:
                return Response({'detail': 'Review is already approved.'}, status=status.HTTP_400_BAD_REQUEST)
            if review.status == ReviewStatus.CLOSED:
                return Response({'detail': 'Cannot approve a closed review.'}, status=status.HTTP_400_BAD_REQUEST)
            notes = request.data.get('notes', '').strip()
            quality_score = request.data.get('quality_score')
            if quality_score is not None:
                try:
                    quality_score = float(quality_score)
                    if not 1 <= quality_score <= 10:
                        return Response({'detail': 'Quality score must be between 1 and 10.'}, status=status.HTTP_400_BAD_REQUEST)
                except (ValueError, TypeError):
                    return Response({'detail': 'Quality score must be a number.'}, status=status.HTTP_400_BAD_REQUEST)
            old_status = review.status
            now = timezone.now()
            review.status = ReviewStatus.APPROVED
            review.outcome = ReviewOutcome.APPROVED
            review.notes = notes
            if quality_score is not None:
                review.quality_score = quality_score
            review.review_completed_by = request.user
            review.review_completed_date = now
            if review.review_requested_date:
                delta = now - review.review_requested_date
                review.time_taken_minutes = int(delta.total_seconds() / 60)
            review.save()
            if review.task_id:
                task = review.task
                task.status = 'completed'
                task.reviewed_by = request.user
                task.review_date = now
                task.save(update_fields=['status', 'reviewed_by', 'review_date', 'updated_at'])
            recipient = review.review_requested_by or (review.task.assignee if review.task else None)
            if recipient and recipient != request.user:
                task_title = review.task.title if review.task else review.subtask.title if review.subtask else 'Task'
                Notification.objects.create(company=review.company, recipient=recipient, notif_type=NotificationType.TASK_REVIEW_APPROVED, title=f'Task Approved: {task_title}', body=f"Your task '{task_title}' was reviewed and approved by {request.user.full_name or request.user.username}.", object_type='task' if review.task else 'subtask', object_id=review.task_id or review.subtask_id)
            self._log('approved', review, before_val={'status': old_status}, after_val={'status': ReviewStatus.APPROVED, 'quality_score': str(quality_score) if quality_score else None, 'completed_by': request.user.full_name, 'completed_date': now.isoformat()})
            return Response(ReviewSerializer(review).data)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.approve: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.approve(request, *args, **kwargs)

class ReviewRejectAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def reject(self, request, pk=None):
        try:
            review = self.get_object()
            if not (self._is_assigned_reviewer(review) or self._is_manager_or_admin()):
                raise PermissionDenied('Only the assigned reviewer can reject work.')
            if review.status in (ReviewStatus.APPROVED, ReviewStatus.CLOSED):
                return Response({'detail': f'Cannot reject a {review.status} review.'}, status=status.HTTP_400_BAD_REQUEST)
            rejection_reason = request.data.get('rejection_reason', '').strip()
            notes = request.data.get('notes', '').strip()
            if not rejection_reason:
                return Response({'detail': 'rejection_reason is required when rejecting work.'}, status=status.HTTP_400_BAD_REQUEST)
            old_status = review.status
            now = timezone.now()
            review.status = ReviewStatus.REJECTED
            review.outcome = ReviewOutcome.REJECTED
            review.rejection_reason = rejection_reason
            review.notes = notes
            review.review_completed_by = request.user
            review.review_completed_date = now
            if review.review_requested_date:
                delta = now - review.review_requested_date
                review.time_taken_minutes = int(delta.total_seconds() / 60)
            review.save()
            if review.task_id:
                task = review.task
                task.status = 'revision_needed'
                task.completion_percentage = 0.0
                task.revision_notes = rejection_reason
                task.revision_count = task.revision_count + 1
                task.save(update_fields=['status', 'completion_percentage', 'revision_notes', 'revision_count', 'updated_at'])
            elif review.subtask_id:
                subtask = review.subtask
                subtask.status = 'revision_needed'
                subtask.completion_percentage = 0.0
                subtask.save(update_fields=['status', 'completion_percentage', 'updated_at'])
            recipient = review.review_requested_by or (review.task.assignee if review.task else None)
            if recipient and recipient != request.user:
                task_title = review.task.title if review.task else review.subtask.title if review.subtask else 'Task'
                Notification.objects.create(company=review.company, recipient=recipient, notif_type=NotificationType.TASK_REJECTED, title=f'Revision Needed: {task_title}', body=f"Your task '{task_title}' requires revision: {rejection_reason}", object_type='task' if review.task else 'subtask', object_id=review.task_id or review.subtask_id)
            self._log('rejected', review, before_val={'status': old_status}, after_val={'status': ReviewStatus.REJECTED, 'rejection_reason': rejection_reason, 'rejected_by': request.user.full_name, 'rejected_date': now.isoformat()})
            return Response(ReviewSerializer(review).data)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.reject: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.reject(request, *args, **kwargs)

class ReviewChecklistAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    """
    GET  — return the review's linked checklist and current responses.
    POST — select/change the checklist (body: {checklist_id}).
    PATCH — save item responses (body: {responses: {item_content: bool}}).
    """
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'

    def _is_reviewer_or_admin(self, review):
        user = self.request.user
        role = getattr(user, 'role', 'employee')
        return review.reviewer_id == user.id or role in ('admin', 'ceo', 'manager')

    def get(self, request, *args, **kwargs):
        try:
            review = self.get_object()
            if not self._is_reviewer_or_admin(review):
                raise PermissionDenied('Only the assigned reviewer can access the checklist.')

            result = {
                'checklist_id': str(review.checklist_id) if review.checklist_id else None,
                'checklist_name': review.checklist.name if review.checklist_id else None,
                'responses': review.checklist_responses or {},
                'items': [],
            }
            if review.checklist_id:
                from apps.product_types.models import ChecklistTemplateItem
                items = ChecklistTemplateItem.objects.filter(
                    checklist=review.checklist
                ).order_by('order', 'created_at')
                result['items'] = [
                    {
                        'id': str(item.id),
                        'content': item.content,
                        'item_type': item.item_type,
                        'is_mandatory': item.is_mandatory,
                        'order': item.order,
                        'checked': bool(review.checklist_responses.get(item.content, False)),
                    }
                    for item in items
                ]
            return Response(result)
        except Exception as e:
            logger.error(f'Error in ReviewChecklistAPIView.get: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

    def post(self, request, *args, **kwargs):
        """Select a checklist from the repository."""
        try:
            review = self.get_object()
            if not self._is_reviewer_or_admin(review):
                raise PermissionDenied('Only the assigned reviewer can select a checklist.')
            if review.status in (ReviewStatus.APPROVED, ReviewStatus.CLOSED):
                return Response({'detail': 'Cannot modify a completed review.'}, status=status.HTTP_400_BAD_REQUEST)

            checklist_id = request.data.get('checklist_id')
            if not checklist_id:
                return Response({'detail': 'checklist_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

            from apps.product_types.models import ChecklistRepository, ChecklistTemplateItem
            try:
                checklist = ChecklistRepository.objects.get(id=checklist_id, company=request.user.company, is_active=True)
            except ChecklistRepository.DoesNotExist:
                return Response({'detail': 'Checklist not found.'}, status=status.HTTP_404_NOT_FOUND)

            # Reset responses when a new checklist is selected
            review.checklist = checklist
            review.checklist_responses = {}
            review.save(update_fields=['checklist', 'checklist_responses', 'updated_at'])

            # Return the full checklist state
            items = ChecklistTemplateItem.objects.filter(checklist=checklist).order_by('order', 'created_at')
            return Response({
                'checklist_id': str(checklist.id),
                'checklist_name': checklist.name,
                'responses': {},
                'items': [
                    {
                        'id': str(item.id),
                        'content': item.content,
                        'item_type': item.item_type,
                        'is_mandatory': item.is_mandatory,
                        'order': item.order,
                        'checked': False,
                    }
                    for item in items
                ],
            })
        except Exception as e:
            logger.error(f'Error in ReviewChecklistAPIView.post: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

    def patch(self, request, *args, **kwargs):
        """Save checkbox responses: {responses: {item_content: true/false}}."""
        try:
            review = self.get_object()
            if not self._is_reviewer_or_admin(review):
                raise PermissionDenied('Only the assigned reviewer can update responses.')
            if review.status in (ReviewStatus.APPROVED, ReviewStatus.CLOSED):
                return Response({'detail': 'Cannot modify a completed review.'}, status=status.HTTP_400_BAD_REQUEST)

            responses = request.data.get('responses', {})
            if not isinstance(responses, dict):
                return Response({'detail': 'responses must be an object.'}, status=status.HTTP_400_BAD_REQUEST)

            # Merge with existing responses (allow partial updates)
            current = review.checklist_responses or {}
            current.update(responses)
            review.checklist_responses = current
            review.save(update_fields=['checklist_responses', 'updated_at'])
            return Response({'responses': review.checklist_responses})
        except Exception as e:
            logger.error(f'Error in ReviewChecklistAPIView.patch: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

class ReviewResubmitAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def resubmit(self, request, pk=None):
        try:
            old_review = self.get_object()
            if old_review.status != ReviewStatus.REJECTED:
                return Response({'detail': 'Only rejected reviews can be resubmitted.'}, status=status.HTTP_400_BAD_REQUEST)
            if old_review.task_id:
                task = old_review.task
                if task.assignee_id != request.user.id and (not self._is_manager_or_admin()):
                    raise PermissionDenied('Only the task assignee can resubmit revised work.')
            now = timezone.now()
            new_review = Review.objects.create(company=request.user.company, task=old_review.task, subtask=old_review.subtask, reviewer=old_review.reviewer, review_requested_by=request.user, review_requested_date=now, status=ReviewStatus.UNDER_REVIEW, outcome=ReviewOutcome.PENDING, round_number=old_review.round_number + 1)
            if old_review.task_id:
                old_review.task.status = 'under_review'
                old_review.task.save(update_fields=['status', 'updated_at'])
            self._log('resubmitted', new_review, before_val={'round_number': old_review.round_number, 'old_review_id': str(old_review.id)}, after_val={'round_number': new_review.round_number, 'new_review_id': str(new_review.id), 'resubmitted_by': request.user.full_name})
            return Response(ReviewSerializer(new_review).data, status=status.HTTP_201_CREATED)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.resubmit: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.resubmit(request, *args, **kwargs)

class ReviewCloseAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def close(self, request, pk=None):
        try:
            review = self.get_object()
            if not (self._is_assigned_reviewer(review) or self._is_manager_or_admin()):
                raise PermissionDenied('Only the assigned reviewer or manager can close a review.')
            if review.status != ReviewStatus.APPROVED:
                return Response({'detail': f'Only approved reviews can be closed. Current status: {review.status}'}, status=status.HTTP_400_BAD_REQUEST)
            now = timezone.now()
            old_status = review.status
            review.status = ReviewStatus.CLOSED
            review.closed_by = request.user
            review.closed_date = now
            review.save(update_fields=['status', 'closed_by', 'closed_date', 'updated_at'])
            self._log('closed', review, before_val={'status': old_status}, after_val={'status': ReviewStatus.CLOSED, 'closed_by': request.user.full_name, 'closed_date': now.isoformat()})
            return Response(ReviewSerializer(review).data)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.close: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.close(request, *args, **kwargs)

class ReviewAddCommentAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def add_comment(self, request, pk=None):
        try:
            review = self.get_object()
            if review.status == ReviewStatus.CLOSED:
                return Response({'detail': 'Cannot comment on a closed review.'}, status=status.HTTP_400_BAD_REQUEST)
            body = request.data.get('body', '').strip()
            if not body:
                return Response({'detail': 'Comment body cannot be empty.'}, status=status.HTTP_400_BAD_REQUEST)
            comment = ReviewComment.objects.create(company=request.user.company, review=review, author=request.user, body=body)
            self._log('comment_added', review, after_val={'comment_id': comment.id, 'author': request.user.full_name, 'body_preview': body[:100]})
            return Response(ReviewCommentSerializer(comment).data, status=status.HTTP_201_CREATED)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.add_comment: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.add_comment(request, *args, **kwargs)

class ReviewCommentsAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def comments(self, request, pk=None):
        try:
            review = self.get_object()
            qs = ReviewComment.objects.filter(company=request.user.company, review=review).select_related('author').order_by('created_at')
            return Response(ReviewCommentSerializer(qs, many=True).data)
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.comments: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.comments(request, *args, **kwargs)

class ReviewActivityHistoryAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def activity_history(self, request, pk=None):
        try:
            review = self.get_object()
            logs = AuditEntry.objects.filter(company=request.user.company, object_type='Review', object_id=review.id).order_by('created_at').select_related('actor')
            return Response([{'id': log.id, 'action': log.action, 'actor_name': log.actor.full_name if log.actor_id else 'System', 'actor_initials': log.actor.initials if log.actor_id else '?', 'timestamp': log.created_at, 'before_value': log.before_value, 'after_value': log.after_value} for log in logs])
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.activity_history: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.activity_history(request, *args, **kwargs)

class ReviewRevisionStatsAPIView(ReviewAccessMixin, BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def revision_stats(self, request, pk=None):
        try:
            review = self.get_object()
            task = review.task
            if not task:
                return Response({'detail': 'No linked task found.'}, status=status.HTTP_404_NOT_FOUND)
            task_reviews = Review.objects.filter(company=request.user.company, task=task)
            return Response({'total_reviews': task_reviews.count(), 'total_rejections': task_reviews.filter(outcome=ReviewOutcome.REJECTED).count(), 'total_revisions': task_reviews.filter(round_number__gt=1).count(), 'current_round': review.round_number, 'avg_quality_score': task_reviews.filter(quality_score__isnull=False).aggregate(avg=Avg('quality_score'))['avg']})
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.revision_stats: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.revision_stats(request, *args, **kwargs)

class ReviewDashboardStatsAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def dashboard_stats(self, request):
        try:
            user = request.user
            qs = scope_reviews_to_user(Review.objects.filter(company=user.company), user)
            qs = apply_branch_scope(qs, request)
            is_mine = request.query_params.get('mine') == 'true' or request.query_params.get('view_mode') == 'mine'
            if is_mine:
                qs = qs.filter(reviewer=user)
            return Response({
                'total': qs.count(), 
                'pending': qs.filter(status=ReviewStatus.PENDING).count(), 
                'under_review': qs.filter(status=ReviewStatus.UNDER_REVIEW).count(), 
                'approved': qs.filter(status=ReviewStatus.APPROVED).count(), 
                'rejected': qs.filter(status=ReviewStatus.REJECTED).count(), 
                'closed': qs.filter(status=ReviewStatus.CLOSED).count()
            })
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.dashboard_stats: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.dashboard_stats(request, *args, **kwargs)

class ReviewMyReviewsAPIView(ReviewListAPIView):
    def get_queryset(self):
        return super().get_queryset().filter(reviewer=self.request.user)

class ReviewPendingReviewsAPIView(ReviewListAPIView):
    def get_queryset(self):
        return super().get_queryset().filter(reviewer=self.request.user, status__in=[ReviewStatus.PENDING, ReviewStatus.UNDER_REVIEW])

class ReviewQualityStatsAPIView(BranchScopedMixin, generics.GenericAPIView):
    serializer_class = ReviewSerializer
    queryset = Review.objects.all()
    permission_classes = [IsAuthenticated, ErpResourcePermission]
    erp_resource = 'reviews'
    def _is_manager_or_admin(self):
        role = getattr(self.request.user, 'role', 'employee')
        return role in ('admin', 'ceo', 'manager')
    def _is_assigned_reviewer(self, review):
        return review.reviewer_id == self.request.user.id
    def _log(self, action_name, review, before_val=None, after_val=None):
        try:
            AuditEntry.objects.create(company=self.request.user.company, actor=self.request.user, action=action_name, object_type='Review', object_id=review.id, object_repr=str(review), before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit: {e}')
    def _work_item_name(self, review):
        if review.task_id:
            return review.task.title
        if review.subtask_id:
            return review.subtask.title
        return 'Unknown'
    def quality_stats(self, request):
        try:
            if not self._is_manager_or_admin():
                raise PermissionDenied('Quality performance is only available to managers.')
            qs = scope_reviews_to_user(
                Review.objects.filter(
                    company=request.user.company,
                    status__in=[ReviewStatus.APPROVED, ReviewStatus.CLOSED, ReviewStatus.REJECTED],
                ),
                request.user,
            )
            total = qs.count()
            if total == 0:
                return Response({'total_reviews': 0, 'approved_count': 0, 'rejected_count': 0, 'approval_rate': 0, 'rejection_rate': 0, 'avg_quality_score': None})
            approved = qs.filter(outcome=ReviewOutcome.APPROVED).count()
            rejected = qs.filter(outcome=ReviewOutcome.REJECTED).count()
            avg_score = qs.filter(quality_score__isnull=False).aggregate(avg=Avg('quality_score'))['avg']
            return Response({'total_reviews': total, 'approved_count': approved, 'rejected_count': rejected, 'approval_rate': round(approved / total * 100, 1) if total else 0, 'rejection_rate': round(rejected / total * 100, 1) if total else 0, 'avg_quality_score': round(float(avg_score), 2) if avg_score else None})
        except Exception as e:
            logger.error(f'Error in ReviewViewSet.quality_stats: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.quality_stats(request, *args, **kwargs)
