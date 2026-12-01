from django.db.models.signals import pre_save, post_save
from django.dispatch import receiver
from .models import FollowUp, FollowUpStatus
from apps.notifications.services import NotificationService

@receiver(pre_save, sender=FollowUp)
def follow_up_pre_save(sender, instance, **kwargs):
    if not instance.pk:
        return
    try:
        old_instance = FollowUp.objects.get(pk=instance.pk)
    except FollowUp.DoesNotExist:
        return

    instance._old_status = old_instance.status
    instance._old_due_date = old_instance.due_date
    instance._old_assignee = old_instance.assignee

@receiver(post_save, sender=FollowUp)
def follow_up_post_save(sender, instance, created, **kwargs):
    if created:
        occ_num = getattr(instance, 'occurrence_number', None)
        if occ_num is None or occ_num <= 1:
            NotificationService.notify_follow_up_assigned(instance)
    else:
        old_status = getattr(instance, '_old_status', None)
        old_due_date = getattr(instance, '_old_due_date', None)
        old_assignee = getattr(instance, '_old_assignee', None)
        
        if old_assignee and old_assignee != instance.assignee:
            NotificationService.notify_follow_up_assigned(instance)

        if old_status and old_status != instance.status:
            if instance.status == FollowUpStatus.COMPLETED:
                NotificationService.notify_follow_up_completed(instance)
            elif instance.status == FollowUpStatus.RESCHEDULED:
                NotificationService.notify_follow_up_rescheduled(instance)
                
        if old_due_date and old_due_date != instance.due_date and instance.status != FollowUpStatus.RESCHEDULED:
            NotificationService.notify_follow_up_rescheduled(instance)
