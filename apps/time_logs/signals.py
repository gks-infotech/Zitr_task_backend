from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django.db.models import Sum, Q
from decimal import Decimal
from .models import TimeLog, TimeCategory
from apps.tasks.models import Task, Subtask


def sync_task_hours_from_logs(task):
    """Recompute total / task / rework hours on a Task from its TimeLog rows."""
    from django.contrib.contenttypes.models import ContentType
    ct = ContentType.objects.get_for_model(Task)
    all_logs = TimeLog.objects.filter(content_type=ct, object_id=task.id)
    total = all_logs.aggregate(Sum('hours_spent'))['hours_spent__sum'] or Decimal('0.00')
    # Match Time Logs UI: rework = category revision_time OR logged while Revision Needed
    revision_q = Q(category=TimeCategory.REVISION_TIME) | Q(task_status_at_log='revision_needed')
    revision_time = all_logs.filter(revision_q).aggregate(Sum('hours_spent'))['hours_spent__sum'] or Decimal('0.00')
    task_time = all_logs.exclude(revision_q).aggregate(Sum('hours_spent'))['hours_spent__sum'] or Decimal('0.00')
    task.total_actual_hours = total
    task.task_time_hours = task_time
    task.revision_time_hours = revision_time
    task.save(update_fields=['total_actual_hours', 'task_time_hours', 'revision_time_hours'])
    return task


def update_parent_hours(time_log):
    if not time_log.content_type:
        return

    model_class = time_log.content_type.model_class()
    if not model_class:
        return

    try:
        parent_obj = model_class.objects.get(id=time_log.object_id)
    except model_class.DoesNotExist:
        return

    if model_class == Task:
        sync_task_hours_from_logs(parent_obj)
        return

    all_logs = TimeLog.objects.filter(
        content_type=time_log.content_type,
        object_id=time_log.object_id,
    )
    total = all_logs.aggregate(Sum('hours_spent'))['hours_spent__sum'] or Decimal('0.00')
    parent_obj.total_actual_hours = total
    parent_obj.save(update_fields=['total_actual_hours'])

@receiver(post_save, sender=TimeLog)
def time_log_post_save(sender, instance, created, **kwargs):
    update_parent_hours(instance)

@receiver(post_delete, sender=TimeLog)
def time_log_post_delete(sender, instance, **kwargs):
    update_parent_hours(instance)
