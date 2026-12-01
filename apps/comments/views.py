import logging
from http.client import responses as HTTP_STATUS_CODES

# pyrefly: ignore [missing-import]
from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, Max, Q
from django.utils import timezone

from rest_framework import generics, status
# pyrefly: ignore [missing-import]
from rest_framework.exceptions import PermissionDenied
# pyrefly: ignore [missing-import]
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

# pyrefly: ignore [missing-import]
from apps.activity_log.models import AuditEntry
from apps.tenancy.branch_scope import apply_branch_scope, default_branch_for_create
from apps.tenancy.mixins import BranchScopedMixin
from apps.tenancy.permissions import ErpResourcePermission, SameTenantPermission
from apps.users.models import User

from .models import Comment
from .serializers import CommentListSerializer, CommentSerializer

logger = logging.getLogger(__name__)


def same_company_comment_q(company_id):
    """Comment, author, and any linked project/task must all belong to the tenant."""
    return (
        Q(company_id=company_id, author__company_id=company_id)
        & (Q(project__isnull=True) | Q(project__company_id=company_id))
        & (Q(task__isnull=True) | Q(task__company_id=company_id))
    )


def apply_company_scope(qs, request):
    company_id = getattr(request.user, 'company_id', None)
    if not company_id:
        return qs.none()
    return qs.filter(same_company_comment_q(company_id))


def apply_role_based_comment_filter(qs, request):
    """
    Non-admins only see comments on projects they own or belong to as team_members
    (and comments on tasks/subtasks/follow-ups under those projects).
    Admins/superusers see all company-scoped comments.
    """
    from django.contrib.contenttypes.models import ContentType

    from apps.follow_ups.models import FollowUp
    from apps.projects.selectors import (
        accessible_project_ids_for_user,
        scope_follow_ups_to_user,
        user_has_company_wide_project_access,
    )
    from apps.tasks.models import Subtask, Task

    user = request.user
    if user_has_company_wide_project_access(user):
        return qs

    project_ids = list(accessible_project_ids_for_user(user))
    task_ct = ContentType.objects.get_for_model(Task)
    subtask_ct = ContentType.objects.get_for_model(Subtask)
    followup_ct = ContentType.objects.get_for_model(FollowUp)

    task_ids = Task.objects.filter(project_id__in=project_ids).values_list('id', flat=True)
    subtask_ids = Subtask.objects.filter(task__project_id__in=project_ids).values_list('id', flat=True)
    followup_ids = scope_follow_ups_to_user(
        FollowUp.objects.filter(company_id=user.company_id), user
    ).values_list('id', flat=True)

    return qs.filter(
        Q(project_id__in=project_ids)
        | Q(task__project_id__in=project_ids)
        | Q(content_type=task_ct, object_id__in=task_ids)
        | Q(content_type=subtask_ct, object_id__in=subtask_ids)
        | Q(content_type=followup_ct, object_id__in=followup_ids)
    ).distinct()


def resolve_parent_project(obj):
    """Recursively resolve the parent Project for Task, Subtask, FollowUp, Stage, Review, etc."""
    if not obj:
        return None
    if obj.__class__.__name__ == 'Project':
        return obj
    if hasattr(obj, 'project') and getattr(obj, 'project', None):
        return obj.project
    if hasattr(obj, 'task') and getattr(obj, 'task', None):
        return resolve_parent_project(obj.task)
    if hasattr(obj, 'content_object') and getattr(obj, 'content_object', None):
        return resolve_parent_project(obj.content_object)
    return None


def resolve_parent_task(obj, depth=0):
    """Task a comment target belongs to: the Task itself, a Subtask's parent, or a FollowUp's linked task."""
    if not obj or depth > 3:
        return None
    from apps.tasks.models import Task
    if isinstance(obj, Task):
        return obj
    task = getattr(obj, 'task', None)
    if isinstance(task, Task):
        return task
    content_object = getattr(obj, 'content_object', None)
    if content_object is not None:
        return resolve_parent_task(content_object, depth + 1)
    return None


COMMENT_LIST_RELATED = (
    'author', 'author__designation', 'project', 'content_type', 'task', 'task__assignee',
)


FOLLOWUP_COMMENT_Q = Q(comment_type='followup') | Q(content_type__model='followup')


def apply_comment_type_filter(qs, request):
    comment_type = request.query_params.get('comment_type')
    if comment_type == 'followup':
        return qs.filter(FOLLOWUP_COMMENT_Q)
    if comment_type == 'general':
        return qs.exclude(FOLLOWUP_COMMENT_Q)
    return qs


class CommentListAPIView(BranchScopedMixin, generics.ListCreateAPIView):
    queryset = Comment.objects.all()
    serializer_class = CommentSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'comments'
    filterset_fields = ['object_id', 'parent', 'project', 'task', 'purpose']

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return CommentListSerializer
        return CommentSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        # CommentsPage (unscoped) stays flat; object-scoped threads keep nested replies
        # unless explicitly disabled with include_replies=false.
        params = self.request.query_params
        if 'include_replies' in params:
            ctx['include_replies'] = params.get('include_replies') == 'true'
        else:
            ctx['include_replies'] = bool(params.get('object_id'))
        return ctx

    def get_queryset(self):
        qs = super().get_queryset().select_related(*COMMENT_LIST_RELATED)
        qs = apply_company_scope(qs, self.request)
        qs = apply_branch_scope(qs, self.request)
        qs = apply_role_based_comment_filter(qs, self.request)
        qs = apply_comment_type_filter(qs, self.request)

        # Support model string names for content_type parameter (e.g. content_type=task)
        ct_param = self.request.query_params.get('content_type')
        if ct_param:
            if ct_param.isdigit():
                qs = qs.filter(content_type_id=int(ct_param))
            else:
                ct = ContentType.objects.filter(model=ct_param.lower()).first()
                if ct:
                    qs = qs.filter(content_type=ct)
                else:
                    qs = qs.none()

        if 'project' in self.request.query_params:
            oldest_first = self.request.query_params.get('order') == 'asc'
            return qs.order_by('created_at' if oldest_first else '-created_at')
        if 'object_id' in self.request.query_params:
            return qs.filter(parent__isnull=True).order_by('created_at')
        return qs
    def perform_create(self, serializer):
        try:
            body = self.request.data.get('body', '')
            company_id = self.request.user.company_id
            mention_ids = self.request.data.get('mention_ids', [])
            mentions = User.objects.filter(id__in=mention_ids, company_id=company_id)
            parent = serializer.validated_data.get('parent')
            if parent is not None and parent.company_id != company_id:
                raise PermissionDenied('You cannot reply to a comment from another organisation.')
            content_type_id = self.request.data.get('content_type')
            object_id = self.request.data.get('object_id')
            project = None
            kwargs = {'company': self.request.user.company, 'author': self.request.user}
            if isinstance(content_type_id, str) and (not content_type_id.isdigit()):
                ct = ContentType.objects.filter(model=content_type_id.lower()).first()
                if ct:
                    kwargs['content_type'] = ct
                else:
                    raise ValueError(f"Unknown content_type model: '{content_type_id}'")
            elif content_type_id:
                kwargs['content_type_id'] = int(content_type_id)
            # Always pass object_id so the comment links to the correct task
            if object_id:
                kwargs['object_id'] = object_id
            target_ct = kwargs.get('content_type') or (
                ContentType.objects.get_for_id(kwargs['content_type_id']) if 'content_type_id' in kwargs else None
            )
            if target_ct is not None and object_id:
                target = target_ct.model_class()._base_manager.filter(pk=object_id).first()
                if target is None or getattr(target, 'company_id', company_id) != company_id:
                    raise PermissionDenied('The item you are commenting on was not found in your organisation.')
            comment = serializer.save(**kwargs)
            linked_obj = comment.content_object

            project = resolve_parent_project(linked_obj)
            if project:
                comment.project = project
            parent_task = resolve_parent_task(linked_obj)
            if parent_task:
                comment.task = parent_task

            # Team membership permission (owner | team_members; admin/superuser exempt)
            from apps.projects.selectors import user_can_access_project

            user = self.request.user
            if project and not user_can_access_project(user, project):
                raise PermissionDenied("Only project team members can post comments on this project's objects.")

            linked_branch = None
            if linked_obj and getattr(linked_obj, 'branch_id', None):
                linked_branch = linked_obj.branch
            elif project and getattr(project, 'branch_id', None):
                linked_branch = project.branch
            else:
                linked_branch = default_branch_for_create(self.request)
            update_fields = []
            if project:
                update_fields.append('project')
            if parent_task:
                update_fields.append('task')
            if linked_branch is not None:
                comment.branch = linked_branch
                update_fields.append('branch')
            if update_fields:
                update_fields.append('updated_at')
                comment.save(update_fields=update_fields)
            comment.mentions.set(mentions)
            self._log_audit('comment_created', comment, after_val={'body': body})
        except Exception as e:
            logger.error(f'Error in CommentViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def _log_audit(self, action_name, comment, before_val=None, after_val=None):
        try:
            linked_obj = comment.content_object
            AuditEntry.objects.create(company=comment.company, actor=self.request.user, action=action_name, object_type=comment.content_type.model, object_id=comment.object_id, object_repr=str(linked_obj) if linked_obj else 'Unknown', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit in CommentViewSet: {e}')

class CommentDetailAPIView(BranchScopedMixin, generics.RetrieveUpdateDestroyAPIView):
    queryset = Comment.objects.all()
    serializer_class = CommentSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'comments'
    filterset_fields = ['object_id', 'parent', 'project']
    def get_queryset(self):
        qs = apply_company_scope(super().get_queryset(), self.request)
        return apply_role_based_comment_filter(qs, self.request)
    def perform_update(self, serializer):
        try:
            comment = self.get_object()
            if comment.author != self.request.user:
                raise PermissionDenied('You can only edit your own comments.')
            before_body = comment.body
            new_body = self.request.data.get('body', before_body)
            mention_ids = self.request.data.get('mention_ids', [])
            mentions = User.objects.filter(id__in=mention_ids, company_id=self.request.user.company_id)
            updated_comment = serializer.save(is_edited=True, edited_at=timezone.now())
            updated_comment.mentions.set(mentions)
            self._log_audit('comment_edited', updated_comment, before_val={'body': before_body}, after_val={'body': new_body})
        except Exception as e:
            logger.error(f'Error in CommentViewSet.perform_update: {e}')
            raise e
    def perform_destroy(self, instance):
        try:
            if instance.author != self.request.user:
                raise PermissionDenied('You can only delete your own comments.')
            before_body = instance.body
            instance.is_deleted = True
            instance.body = ''
            instance.save(update_fields=['is_deleted', 'body'])
            self._log_audit('comment_deleted', instance, before_val={'body': before_body})
        except Exception as e:
            logger.error(f'Error in CommentViewSet.perform_destroy: {e}')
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
    def _log_audit(self, action_name, comment, before_val=None, after_val=None):
        try:
            linked_obj = comment.content_object
            AuditEntry.objects.create(company=comment.company, actor=self.request.user, action=action_name, object_type=comment.content_type.model, object_id=comment.object_id, object_repr=str(linked_obj) if linked_obj else 'Unknown', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit in CommentViewSet: {e}')

class CommentProjectsSummaryAPIView(BranchScopedMixin, generics.GenericAPIView):
    queryset = Comment.objects.all()
    serializer_class = CommentSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission, ErpResourcePermission]
    erp_resource = 'comments'
    filterset_fields = ['object_id', 'parent', 'project']
    def _log_audit(self, action_name, comment, before_val=None, after_val=None):
        try:
            linked_obj = comment.content_object
            AuditEntry.objects.create(company=comment.company, actor=self.request.user, action=action_name, object_type=comment.content_type.model, object_id=comment.object_id, object_repr=str(linked_obj) if linked_obj else 'Unknown', before_value=before_val, after_value=after_val)
        except Exception as e:
            logger.error(f'Error logging audit in CommentViewSet: {e}')
    def projects_summary(self, request):
        try:
            qs = Comment.objects.filter(project__isnull=False, is_deleted=False)
            qs = apply_company_scope(qs, request)
            qs = apply_branch_scope(qs, request)
            qs = apply_role_based_comment_filter(qs, request)
            qs = apply_comment_type_filter(qs, request)

            # Single GROUP BY — strip default Meta.ordering so DISTINCT/GROUP BY stay clean.
            aggregated = (
                qs.order_by()
                .values('project_id')
                .annotate(
                    comments_count=Count('id', distinct=True),
                    followups_count=Count('id', filter=FOLLOWUP_COMMENT_Q, distinct=True),
                    tasks_count=Count('task_id', distinct=True),
                    latest_at=Max('created_at'),
                    project_name=Max('project__name'),
                )
            )

            order = (request.query_params.get('order') or 'desc').lower()
            aggregated = aggregated.order_by(
                'latest_at' if order == 'asc' else '-latest_at',
                'project_id',
            )

            try:
                page = max(int(request.query_params.get('page', 1)), 1)
            except (TypeError, ValueError):
                page = 1
            try:
                page_size = min(max(int(request.query_params.get('page_size', 15)), 1), 100)
            except (TypeError, ValueError):
                page_size = 15

            total_count = aggregated.count()
            start = (page - 1) * page_size
            page_rows = list(aggregated[start:start + page_size])

            if not page_rows:
                return Response({
                    'count': total_count,
                    'next': None,
                    'previous': None,
                    'results': [],
                })

            pids = [row['project_id'] for row in page_rows]

            # One query for latest comment per project (PostgreSQL DISTINCT ON).
            latest_comments = (
                qs.filter(project_id__in=pids)
                .select_related(*COMMENT_LIST_RELATED)
                .order_by('project_id', '-created_at')
                .distinct('project_id')
            )
            latest_map = {c.project_id: c for c in latest_comments}

            results = []
            for row in page_rows:
                pid = row['project_id']
                latest = latest_map.get(pid)
                if not latest:
                    continue
                author = latest.author
                task = latest.task if latest.task_id else None
                # Slim payload — FE summary only needs preview fields (skip NestedCommentSerializer replies).
                results.append({
                    'project_id': pid,
                    'project_name': row.get('project_name') or (latest.project.name if latest.project else 'Unknown'),
                    'comments_count': row.get('comments_count', 0),
                    'followups_count': row.get('followups_count', 0),
                    'tasks_count': row.get('tasks_count', 0),
                    'latest_comment': {
                        'id': str(latest.id),
                        'author_name': author.full_name if author else None,
                        'author_initials': getattr(author, 'initials', None) if author else None,
                        'task_code': getattr(task, 'task_code', None) if task else None,
                        'body': latest.body,
                        'created_at': latest.created_at.isoformat() if latest.created_at else None,
                        'comment_type': latest.comment_type,
                    },
                })

            has_next = start + page_size < total_count
            has_prev = page > 1
            return Response({
                'count': total_count,
                'next': f'?page={page + 1}&page_size={page_size}' if has_next else None,
                'previous': f'?page={page - 1}&page_size={page_size}' if has_prev else None,
                'results': results,
            })
        except Exception as e:
            logger.error(f'Error in CommentViewSet.projects_summary: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def get(self, request, *args, **kwargs):
        return self.projects_summary(request, *args, **kwargs)
