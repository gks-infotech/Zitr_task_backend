from django.db.models.signals import pre_save, post_save, post_delete
from django.dispatch import receiver
from .models import Task, Subtask, TaskStatus
from apps.notifications.services import NotificationService
from apps.activity_log.models import AuditEntry

@receiver(pre_save, sender=Task)
def task_pre_save(sender, instance, **kwargs):
    if not instance.pk:
        return
    try:
        old_instance = Task.objects.get(pk=instance.pk)
    except Task.DoesNotExist:
        return

    instance._old_status = old_instance.status
    instance._old_assignee = old_instance.assignee
    instance._old_due_date = old_instance.due_date

@receiver(post_delete, sender=Task)
def task_post_delete(sender, instance, **kwargs):
    actor = getattr(instance, 'last_updated_by', None) or getattr(instance, 'created_by', None) or getattr(instance.project, 'owner', None)
    if not actor:
        return  # Cannot log without an actor
    
    AuditEntry.objects.create(
        company=instance.company,
        actor=actor,
        action='deleted',
        object_type='Task',
        object_id=instance.id,
        object_repr=str(instance),
        parent_project_id=str(instance.project_id) if getattr(instance, 'project_id', None) else None,
        parent_project_name=instance.project.name if getattr(instance, 'project_id', None) else None
    )

@receiver(post_save, sender=Task)
def task_post_save(sender, instance, created, **kwargs):
    if created:
        # Use project owner as fallback if created_by is not set
        actor = instance.created_by or (instance.project.owner if getattr(instance, 'project_id', None) else None)
        try:
            AuditEntry.objects.create(
                company=instance.company,
                actor=actor,
                action='created',
                object_type='Task',
                object_id=instance.id,
                object_repr=str(instance),
                parent_project_id=str(instance.project_id) if getattr(instance, 'project_id', None) else None,
                parent_project_name=instance.project.name if getattr(instance, 'project_id', None) else None,
                after_value={
                    'title': instance.title,
                    'status': instance.status,
                    'assignee': instance.assignee.full_name if getattr(instance, 'assignee', None) else None,
                }
            )
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f'Failed to create AuditEntry for Task {instance.id}: {e}')
        if instance.task_type == Task.TaskType.AD_HOC:
            NotificationService.notify_adhoc_task_assigned(instance)
        else:
            NotificationService.notify_task_assigned(instance)
        return

    old_status   = getattr(instance, '_old_status',   None)
    old_assignee = getattr(instance, '_old_assignee', None)
    old_due_date = getattr(instance, '_old_due_date', None)

    # ── Notifications ────────────────────────────────────────────────────────
    # Only send reassignment notification when the assignee actually changed.
    if old_assignee and old_assignee != instance.assignee:
        if instance.task_type == Task.TaskType.AD_HOC:
            NotificationService.notify_adhoc_task_assigned(instance)
        else:
            NotificationService.notify_task_assigned(instance)

    # Only send rescheduled notification when the due date actually changed.
    if old_due_date and old_due_date != instance.due_date:
        NotificationService.notify_task_rescheduled(instance)

    # ── AuditEntry (signal-level) ────────────────────────────────────────────
    # When perform_update() in the view handles this save it sets
    # _skip_audit_signal = True on the instance and writes its own precise
    # per-field AuditEntry rows (assigned / rescheduled / updated …).
    # Skip the coarse signal-level entry in that case to avoid duplicates
    # and to prevent spurious 'rescheduled' entries during pure reassignments.
    if getattr(instance, '_skip_audit_signal', False):
        # Notifications for status transitions are still sent below if needed.
        pass
    elif old_status and old_status != instance.status:
        actor = instance.last_updated_by or instance.created_by or (instance.project.owner if getattr(instance, 'project_id', None) else None)
        try:
            AuditEntry.objects.create(
                company=instance.company,
                actor=actor,
                action='status_changed',
                object_type='Task',
                object_id=instance.id,
                object_repr=str(instance),
                parent_project_id=str(instance.project_id) if getattr(instance, 'project_id', None) else None,
                parent_project_name=instance.project.name if getattr(instance, 'project_id', None) else None,
                before_value={'status': old_status},
                after_value={'status': instance.status}
            )
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f'Failed to create status_changed AuditEntry for Task {instance.id}: {e}')
    else:
        # Generic update log only when the view did NOT handle audit logging.
        actor = instance.last_updated_by or instance.created_by or (instance.project.owner if getattr(instance, 'project_id', None) else None)
        try:
            AuditEntry.objects.create(
                company=instance.company,
                actor=actor,
                action='updated',
                object_type='Task',
                object_id=instance.id,
                object_repr=str(instance),
                parent_project_id=str(instance.project_id) if getattr(instance, 'project_id', None) else None,
                parent_project_name=instance.project.name if getattr(instance, 'project_id', None) else None,
                after_value={
                    'title': instance.title,
                    'status': instance.status,
                    'assignee': instance.assignee.full_name if getattr(instance, 'assignee', None) else None,
                }
            )
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f'Failed to create updated AuditEntry for Task {instance.id}: {e}')

    # ── Status-transition notifications ──────────────────────────────────────
    if old_status != instance.status:
        if instance.status == TaskStatus.ON_HOLD:
            NotificationService.notify_task_on_hold(instance)
        elif instance.status == TaskStatus.BLOCKED:
            NotificationService.notify_task_blocked(instance)
        elif instance.status == TaskStatus.WAITING_FOR_CLIENT:
            NotificationService.notify_task_waiting_client(instance)
        elif instance.status == TaskStatus.UNDER_REVIEW:
            NotificationService.notify_task_routed_reviewer(instance)
        elif instance.status == TaskStatus.REVISION_NEEDED:
            NotificationService.notify_task_rejected(instance)
        elif instance.status == TaskStatus.COMPLETED:
            NotificationService.notify_task_review_approved(instance)
            NotificationService.notify_task_completed(instance)
        elif instance.status == TaskStatus.CANCELLED:
            NotificationService.notify_task_cancelled(instance)

    if instance.status == TaskStatus.COMPLETED and not getattr(instance, '_skip_subtask_cascade', False):
        from django.utils import timezone
        # Determine who completed the task: prefer completed_by, fall back to last_updated_by
        completer = getattr(instance, 'completed_by', None) or getattr(instance, 'last_updated_by', None)
        for subtask in instance.subtasks.exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED]):
            subtask.status = TaskStatus.COMPLETED
            subtask.completion_percentage = 100
            subtask.completed_by = completer  # Set to actual user; None means system-auto-complete
            subtask.completion_date = timezone.now()
            subtask._skip_parent_rollup = True
            subtask.save()

@receiver(pre_save, sender=Subtask)
def subtask_pre_save(sender, instance, **kwargs):
    if not instance.pk:
        return
    try:
        old_instance = Subtask.objects.get(pk=instance.pk)
        instance._old_status = old_instance.status
        instance._old_assignee = old_instance.assignee
    except Subtask.DoesNotExist:
        return

@receiver(post_delete, sender=Subtask)
def subtask_post_delete(sender, instance, **kwargs):
    actor = getattr(instance, 'last_updated_by', None) or getattr(instance, 'created_by', None) or (getattr(instance.task.project, 'owner', None) if getattr(instance, 'task', None) else None)

    parent = getattr(instance, 'task', None)
    if parent is not None:
        try:
            from apps.tasks.services import sync_parent_task_from_action_items
            sync_parent_task_from_action_items(parent, actor=actor)
        except Exception:
            pass

    if not actor:
        return
        
    AuditEntry.objects.create(
        company=instance.company,
        actor=actor,
        action='deleted',
        object_type='Subtask',
        object_id=instance.id,
        object_repr=str(instance),
        parent_project_id=str(instance.task.project_id) if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None,
        parent_project_name=instance.task.project.name if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None
    )

def _rollup_parent_from_subtask(instance):
    if getattr(instance, '_skip_parent_rollup', False):
        return
    parent = getattr(instance, 'task', None)
    if parent is None:
        return
    try:
        from apps.tasks.services import sync_parent_task_from_action_items
        actor = getattr(instance, 'last_updated_by', None) or getattr(instance, 'created_by', None)
        sync_parent_task_from_action_items(parent, actor=actor)
    except Exception:
        pass


@receiver(post_save, sender=Subtask)
def subtask_post_save(sender, instance, created, **kwargs):
    if created:
        AuditEntry.objects.create(
            company=instance.company,
            actor=instance.created_by,
            action='created',
            object_type='Subtask',
            object_id=instance.id,
            object_repr=str(instance),
            parent_project_id=str(instance.task.project_id) if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None,
            parent_project_name=instance.task.project.name if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None,
            after_value={
                'title': instance.title,
                'status': instance.status,
            }
        )
        if instance.assignee:
            NotificationService.notify_subtask_assigned(instance)
        if instance.status == 'waiting_for_client':
            NotificationService.notify_subtask_waiting_client(instance)
        _rollup_parent_from_subtask(instance)
        return

    old_status = getattr(instance, '_old_status', None)
    old_assignee = getattr(instance, '_old_assignee', None)

    # Notify on reassignment (create path already notified above).
    if instance.assignee and old_assignee != instance.assignee:
        NotificationService.notify_subtask_assigned(instance)

    # ── AuditEntry (signal-level) ─────────────────────────────────────────────
    # When the view (SubtaskDetailAPIView.perform_update or
    # SubtaskSaveProgressAPIView) handles this save it sets
    # _skip_audit_signal = True and writes its own precise per-field entries.
    # Skip the coarse signal-level entry to avoid duplicates.
    if getattr(instance, '_skip_audit_signal', False):
        pass  # view already handles audit logging
    elif old_status and old_status != instance.status:
        AuditEntry.objects.create(
            company=instance.company,
            actor=instance.last_updated_by,
            action='status_changed',
            object_type='Subtask',
            object_id=instance.id,
            object_repr=str(instance),
            parent_project_id=str(instance.task.project_id) if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None,
            parent_project_name=instance.task.project.name if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None,
            before_value={'status': old_status},
            after_value={'status': instance.status}
        )
    else:
        # Generic update log only when the view did NOT handle audit logging.
        AuditEntry.objects.create(
            company=instance.company,
            actor=instance.last_updated_by,
            action='updated',
            object_type='Subtask',
            object_id=instance.id,
            object_repr=str(instance),
            parent_project_id=str(instance.task.project_id) if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None,
            parent_project_name=instance.task.project.name if getattr(instance, 'task', None) and getattr(instance.task, 'project_id', None) else None,
            after_value={
                'title': instance.title,
                'status': instance.status,
            }
        )

    # Status-transition notifications always fire regardless of audit suppression.
    if instance.status == 'waiting_for_client':
        NotificationService.notify_subtask_waiting_client(instance)

    _rollup_parent_from_subtask(instance)

