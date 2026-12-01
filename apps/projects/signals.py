from django.db.models.signals import post_save, post_delete, pre_save
from django.dispatch import receiver
from apps.tasks.models import Task, TaskStatus
from apps.projects.models import StageInstance, Project
from apps.activity_log.models import AuditEntry


@receiver([post_save, post_delete], sender=Task)
def update_stage_completion(sender, instance, **kwargs):
    """Recalculate stage completion and project progress when a task is saved or deleted."""
    try:
        stage = getattr(instance, 'stage_instance', None)
    except Exception:
        stage = None

    if stage:
        from django.db.models import Sum
        from django.utils import timezone
        tasks = stage.tasks.all()
        total = tasks.count()
        if total > 0:
            total_percentage = tasks.aggregate(total=Sum('completion_percentage'))['total'] or 0
            stage.completion_percentage = round((total_percentage / total), 2)
            # Frozen stage statuses must not be overwritten by task progress recalculation.
            if stage.status in (
                StageInstance.StageStatus.ON_HOLD,
                StageInstance.StageStatus.CANCELLED,
                StageInstance.StageStatus.SKIPPED,
            ):
                stage.save(update_fields=['completion_percentage'])
            else:
                # Under Review tasks may be at 100% — stage completes only when all are Completed
                relevant = tasks.exclude(status__in=[TaskStatus.CANCELLED, TaskStatus.ARCHIVED])
                all_tasks_completed = (
                    relevant.exists()
                    and not relevant.exclude(status=TaskStatus.COMPLETED).exists()
                )
                update_fields = ['completion_percentage', 'status', 'completed_date', 'completed_by']
                if stage.completion_percentage >= 100 and all_tasks_completed:
                    stage.status = 'completed'
                    if not stage.completed_date:
                        stage.completed_date = timezone.now()
                    # Actual End = real completion day (never Planned End).
                    if not stage.actual_end_date:
                        stage.actual_end_date = timezone.now().date()
                        update_fields.append('actual_end_date')
                    if not stage.actual_start_date:
                        stage.actual_start_date = timezone.now().date()
                        update_fields.append('actual_start_date')
                elif stage.status == 'completed' or (stage.completion_percentage > 0 and stage.status == 'not_started'):
                    stage.status = 'in_progress'
                    stage.completed_date = None
                    stage.completed_by = None
                    # Actual Start = when work on the stage actually begins.
                    if not stage.actual_start_date:
                        stage.actual_start_date = timezone.now().date()
                        update_fields.append('actual_start_date')
                    # Do not keep a pre-copied Planned End as Actual End while open.
                    if stage.actual_end_date and (
                        not stage.planned_end_date or stage.actual_end_date == stage.planned_end_date
                    ):
                        stage.actual_end_date = None
                        update_fields.append('actual_end_date')
                elif stage.completion_percentage >= 100 and not all_tasks_completed and stage.status != 'in_progress':
                    stage.status = 'in_progress'
                    stage.completed_date = None
                    stage.completed_by = None
                    if not stage.actual_start_date:
                        stage.actual_start_date = timezone.now().date()
                        update_fields.append('actual_start_date')
                    if stage.actual_end_date and (
                        not stage.planned_end_date or stage.actual_end_date == stage.planned_end_date
                    ):
                        stage.actual_end_date = None
                        update_fields.append('actual_end_date')
                stage.save(update_fields=list(dict.fromkeys(update_fields)))

    # Also recalculate project progress (for both stage-based and task-based projects)
    try:
        project = getattr(instance, 'project', None) or (stage.project if stage else None)
        if project:
            project.recalculate_progress()
    except Exception:
        pass


@receiver(pre_save, sender=StageInstance)
def track_stage_changes(sender, instance, **kwargs):
    """Track stage field changes and write audit log."""
    if not instance.pk:
        return
    try:
        old_instance = StageInstance.objects.get(pk=instance.pk)
        instance._old_status = old_instance.status
    except StageInstance.DoesNotExist:
        return

    changes = {}
    if old_instance.status != instance.status:
        changes['status'] = {'old': old_instance.status, 'new': instance.status}
    if old_instance.planned_start_date != instance.planned_start_date:
        changes['planned_start_date'] = {
            'old': str(old_instance.planned_start_date) if old_instance.planned_start_date else None,
            'new': str(instance.planned_start_date) if instance.planned_start_date else None
        }
    if old_instance.planned_end_date != instance.planned_end_date:
        changes['planned_end_date'] = {
            'old': str(old_instance.planned_end_date) if old_instance.planned_end_date else None,
            'new': str(instance.planned_end_date) if instance.planned_end_date else None
        }

    if changes:
        AuditEntry.objects.create(
            company=instance.company,
            actor=instance.project.owner,
            action='updated_stage',
            object_type='StageInstance',
            object_id=instance.id,
            object_repr=instance.name,
            parent_project_id=str(instance.project_id) if getattr(instance, 'project_id', None) else None,
            parent_project_name=instance.project.name if getattr(instance, 'project_id', None) else None,
            field_changed='status' if 'status' in changes else None,
            previous_value={'status': old_instance.status} if 'status' in changes else {k: v['old'] for k, v in changes.items()},
            new_value={'status': instance.status} if 'status' in changes else {k: v['new'] for k, v in changes.items()},
            before_value={k: v['old'] for k, v in changes.items()},
            after_value={k: v['new'] for k, v in changes.items()},
        )


@receiver(post_save, sender=StageInstance)
def update_project_progress_on_stage_save(sender, instance, **kwargs):
    """Recalculate project progress whenever a stage status is updated."""
    # Avoid recursion — only when stage status might have changed
    instance.project.recalculate_progress()
    
    # Notify Stage Completed
    old_status = getattr(instance, '_old_status', None)
    if old_status and old_status != instance.status and instance.status == 'completed':
        from apps.notifications.services import NotificationService
        NotificationService.notify_stage_completed(instance)


@receiver(pre_save, sender=Project)
def track_project_status_changes(sender, instance, **kwargs):
    """Track project status changes and write audit log."""
    if not instance.pk:
        return
    try:
        old_instance = Project.objects.get(pk=instance.pk)
    except Project.DoesNotExist:
        return

    if old_instance.status != instance.status:
        AuditEntry.objects.create(
            company=instance.company,
            actor=instance.owner,  # Use project owner as actor for automated changes
            action='status_changed',
            object_type='Project',
            object_id=instance.id,
            object_repr=instance.name,
            parent_project_id=str(instance.id),
            parent_project_name=instance.name,
            field_changed='status',
            previous_value={'status': old_instance.status},
            new_value={'status': instance.status},
            before_value={'status': old_instance.status},
            after_value={'status': instance.status},
        )

