from django.db.models.signals import post_save, m2m_changed
from django.dispatch import receiver
from .models import Comment
from apps.notifications.services import NotificationService

@receiver(post_save, sender=Comment)
def comment_post_save(sender, instance, created, **kwargs):
    if created and not instance.is_deleted:
        linked_obj = instance.content_object
        if linked_obj:
            model_name = instance.content_type.model
            if model_name == 'task':
                NotificationService.notify_new_comment_resolved(
                    company=instance.company, 
                    task=linked_obj, 
                    comment_text=instance.body, 
                    author=instance.author
                )
            elif model_name == 'subtask':
                recipients = set()
                if getattr(linked_obj, 'assignee', None) and linked_obj.assignee != instance.author:
                    recipients.add(linked_obj.assignee)
                if hasattr(linked_obj, 'task') and linked_obj.task.assignee and linked_obj.task.assignee != instance.author:
                    recipients.add(linked_obj.task.assignee)
                for r in recipients:
                    NotificationService._send(
                        company=instance.company,
                        recipient=r,
                        notif_type='new_comment',
                        priority='low',
                        title=f"New Comment on Subtask: {linked_obj.title}",
                        body=f"A new comment was added to subtask '{linked_obj.title}'.",
                        obj=linked_obj,
                        send_email=False
                    )
            elif model_name == 'followup':
                recipients = set()
                if getattr(linked_obj, 'assignee', None) and linked_obj.assignee != instance.author:
                    recipients.add(linked_obj.assignee)
                if getattr(linked_obj, 'created_by', None) and linked_obj.created_by != instance.author:
                    recipients.add(linked_obj.created_by)
                for r in recipients:
                    NotificationService._send(
                        company=instance.company,
                        recipient=r,
                        notif_type='new_comment',
                        priority='low',
                        title=f"New Comment on Follow-up: {linked_obj.title}",
                        body=f"A new comment was added to follow-up '{linked_obj.title}'.",
                        obj=linked_obj,
                        send_email=False
                    )

@receiver(m2m_changed, sender=Comment.mentions.through)
def comment_mentions_changed(sender, instance, action, pk_set, **kwargs):
    if action == 'post_add' and pk_set:
        from apps.users.models import User
        users = User.objects.filter(pk__in=pk_set)
        linked_obj = getattr(instance, 'content_object', None)
        if linked_obj:
            title = getattr(linked_obj, 'title', getattr(linked_obj, 'name', 'an item'))
            for mentioned_user in users:
                if mentioned_user != instance.author:
                    NotificationService.notify_comment_mention(
                        company=instance.company,
                        task=linked_obj,
                        mentioned_user=mentioned_user
                    )

