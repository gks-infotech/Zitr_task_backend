import logging
from django.utils import timezone
from .models import Notification, NotificationType, Priority
from apps.users.models import User, Role

logger = logging.getLogger(__name__)

# Canonical entity keys used by FE deep-linking / NotificationSerializer.link_path
_OBJECT_TYPE_ALIASES = {
    'Task': 'task',
    'Subtask': 'subtask',
    'Project': 'project',
    'FollowUp': 'followup',
    'Review': 'review',
    'StageInstance': 'stage',
}


class NotificationService:
    @staticmethod
    def _canonical_object_type(obj) -> str:
        if obj is None:
            return ''
        name = obj.__class__.__name__
        return _OBJECT_TYPE_ALIASES.get(name, name.lower())

    @staticmethod
    def _send(company, recipient, notif_type, priority, title, body, obj=None, send_email=False,
              object_type=None, object_id=None):
        if not recipient:
            return None

        resolved_type = object_type if object_type is not None else NotificationService._canonical_object_type(obj)
        resolved_id = object_id if object_id is not None else (getattr(obj, 'id', None) if obj is not None else None)

        notif = Notification.objects.create(
            company=company,
            recipient=recipient,
            notif_type=notif_type,
            priority=priority,
            title=title,
            body=body,
            object_type=resolved_type or '',
            object_id=resolved_id,
            email_sent=send_email
        )
        
        if send_email:
            logger.info(f"EMAIL SENT to {recipient.email}: {title}")
        
        return notif

    # 1. Task assigned to employee
    @classmethod
    def notify_task_assigned(cls, task):
        cls._send(
            company=task.company,
            recipient=task.assignee,
            notif_type=NotificationType.TASK_ASSIGNED,
            priority=Priority.HIGH,
            title=f"Task Assigned: {task.title}",
            body=f"You have been assigned a new task: {task.title}.",
            obj=task,
            send_email=True
        )

    @classmethod
    def notify_subtask_assigned(cls, subtask):
        cls._send(
            company=subtask.company,
            recipient=subtask.assignee,
            notif_type=NotificationType.SUBTASK_ASSIGNED,
            priority=Priority.HIGH,
            title=f"Subtask Assigned: {subtask.title}",
            body=f'You have been assigned to subtask "{subtask.title}".',
            obj=subtask,
            send_email=True
        )

    # 2. Task due tomorrow
    @classmethod
    def notify_task_due_tomorrow(cls, task):
        cls._send(
            company=task.company,
            recipient=task.assignee,
            notif_type=NotificationType.TASK_DUE_TOMORROW,
            priority=Priority.HIGH,
            title=f"Reminder: Task Due Tomorrow",
            body=f"Your task '{task.title}' is due tomorrow.",
            obj=task,
            send_email=True
        )

    # 3. Task is overdue
    @classmethod
    def notify_task_overdue(cls, task):
        recipients = {task.assignee}
        if task.project and task.project.owner:
            recipients.add(task.project.owner)
        
        for recipient in recipients:
            cls._send(
                company=task.company,
                recipient=recipient,
                notif_type=NotificationType.TASK_OVERDUE,
                priority=Priority.HIGH,
                title=f"Task Overdue: {task.title}",
                body=f"Task '{task.title}' is overdue.",
                obj=task,
                send_email=False
            )

    # 4. Task rescheduled
    @classmethod
    def notify_task_rescheduled(cls, task):
        recipients = set()
        if task.project and task.project.owner:
            recipients.add(task.project.owner)
        if getattr(task.project, 'manager', None):
            recipients.add(task.project.manager)
            
        for recipient in recipients:
            cls._send(
                company=task.company,
                recipient=recipient,
                notif_type=NotificationType.TASK_RESCHEDULED,
                priority=Priority.MEDIUM,
                title=f"Task Rescheduled: {task.title}",
                body=f"Task '{task.title}' has been rescheduled to {task.due_date}.",
                obj=task,
                send_email=False
            )

    # 5. Task status changed to On Hold
    @classmethod
    def notify_task_on_hold(cls, task):
        # Reporting Manager fallback -> Project Owner
        recipients = set()
        if task.project and task.project.owner:
            recipients.add(task.project.owner)
            
        for recipient in recipients:
            cls._send(
                company=task.company,
                recipient=recipient,
                notif_type=NotificationType.TASK_ON_HOLD,
                priority=Priority.MEDIUM,
                title=f"Task On Hold: {task.title}",
                body=f"Task '{task.title}' has been put on hold.",
                obj=task,
                send_email=False
            )

    # 6. Task status changed to Blocked
    @classmethod
    def notify_task_blocked(cls, task):
        recipients = set()
        if task.project and task.project.owner:
            recipients.add(task.project.owner)
        if getattr(task.project, 'manager', None):
            recipients.add(task.project.manager)
            
        for recipient in recipients:
            cls._send(
                company=task.company,
                recipient=recipient,
                notif_type=NotificationType.TASK_BLOCKED,
                priority=Priority.HIGH,
                title=f"Task Blocked: {task.title}",
                body=f"Task '{task.title}' is blocked.",
                obj=task,
                send_email=False
            )

    # 7. Task status - Waiting for Client
    @classmethod
    def notify_task_waiting_client(cls, task):
        if task.project and task.project.owner:
            cls._send(
                company=task.company,
                recipient=task.project.owner,
                notif_type=NotificationType.TASK_WAITING_CLIENT,
                priority=Priority.HIGH,
                title=f"Task Waiting for Client: {task.title}",
                body=f"Task '{task.title}' is waiting for client.",
                obj=task,
                send_email=False
            )

    # 8. Task marked complete - routed to reviewer
    @classmethod
    def notify_task_routed_reviewer(cls, task):
        if getattr(task, 'reviewer', None):
            cls._send(
                company=task.company,
                recipient=task.reviewer,
                notif_type=NotificationType.TASK_ROUTED_REVIEWER,
                priority=Priority.HIGH,
                title=f"Task Ready for Review: {task.title}",
                body=f"Task '{task.title}' has been completed and needs your review.",
                obj=task,
                send_email=True
            )

    # 9. Task rejected - sent back for revision
    @classmethod
    def notify_task_rejected(cls, task):
        cls._send(
            company=task.company,
            recipient=task.assignee,
            notif_type=NotificationType.TASK_REJECTED,
            priority=Priority.HIGH,
            title=f"Task Revision Needed: {task.title}",
            body=f"Your task '{task.title}' requires revision.",
            obj=task,
            send_email=True
        )

    # 10. Task fully completed - review approved
    @classmethod
    def notify_task_review_approved(cls, task):
        if task.project and task.project.owner:
            cls._send(
                company=task.company,
                recipient=task.project.owner,
                notif_type=NotificationType.TASK_REVIEW_APPROVED,
                priority=Priority.MEDIUM,
                title=f"Task Approved: {task.title}",
                body=f"Task '{task.title}' has been fully completed and approved.",
                obj=task,
                send_email=False
            )

    # 10b. Task completed - notify owner and reviewer
    @classmethod
    def notify_task_completed(cls, task):
        recipients = set()
        if task.project and task.project.owner:
            recipients.add(task.project.owner)
        if getattr(task, 'reviewer', None) and task.reviewer != task.assignee:
            recipients.add(task.reviewer)
            
        for recipient in recipients:
            cls._send(
                company=task.company,
                recipient=recipient,
                notif_type=NotificationType.TASK_COMPLETED,
                priority=Priority.HIGH if recipient == getattr(task, 'reviewer', None) else Priority.MEDIUM,
                title=f"Task Completed: {task.title}",
                body=f"Task '{task.title}' has been completed.",
                obj=task,
                send_email=True if recipient == getattr(task, 'reviewer', None) else False
            )

    # 11. Task cancelled
    @classmethod
    def notify_task_cancelled(cls, task):
        recipients = {task.assignee}
        if task.project and task.project.owner:
            recipients.add(task.project.owner)
            
        for recipient in recipients:
            cls._send(
                company=task.company,
                recipient=recipient,
                notif_type=NotificationType.TASK_CANCELLED,
                priority=Priority.MEDIUM,
                title=f"Task Cancelled: {task.title}",
                body=f"Task '{task.title}' has been cancelled.",
                obj=task,
                send_email=False
            )

    # 12. Stage marked complete
    @classmethod
    def notify_stage_completed(cls, stage):
        recipients = set()
        if getattr(stage, 'project', None) and stage.project.owner:
            recipients.add(stage.project.owner)
        admins = User.objects.filter(company=stage.company, role=Role.ADMIN)
        recipients.update(admins)
            
        for recipient in recipients:
            cls._send(
                company=stage.company,
                recipient=recipient,
                notif_type=NotificationType.STAGE_COMPLETED,
                priority=Priority.HIGH,
                title=f"Stage Completed: {stage.name}",
                body=f"Stage '{stage.name}' in project '{stage.project.name}' is complete and ready to invoice.",
                obj=stage,
                send_email=False
            )

    # 13. Stage approaching deadline
    @classmethod
    def notify_stage_deadline_approaching(cls, stage):
        recipients = set()
        if getattr(stage, 'project', None) and stage.project.owner:
            recipients.add(stage.project.owner)
        if getattr(stage, 'owner', None):
            recipients.add(stage.owner)
            
        for recipient in recipients:
            cls._send(
                company=stage.company,
                recipient=recipient,
                notif_type=NotificationType.STAGE_DEADLINE_APPROACHING,
                priority=Priority.MEDIUM,
                title=f"Stage Deadline Approaching: {stage.name}",
                body=f"Stage '{stage.name}' is approaching its deadline in 3 days.",
                obj=stage,
                send_email=False
            )

    # 14. Stage overdue
    @classmethod
    def notify_stage_overdue(cls, stage):
        recipients = set()
        if getattr(stage, 'project', None) and stage.project.owner:
            recipients.add(stage.project.owner)
        if getattr(stage, 'project', None) and getattr(stage.project, 'manager', None):
            recipients.add(stage.project.manager)
            
        for recipient in recipients:
            cls._send(
                company=stage.company,
                recipient=recipient,
                notif_type=NotificationType.STAGE_OVERDUE,
                priority=Priority.HIGH,
                title=f"Stage Overdue: {stage.name}",
                body=f"Stage '{stage.name}' is overdue.",
                obj=stage,
                send_email=False
            )

    # 15. Follow-up assigned
    @classmethod
    def notify_follow_up_assigned(cls, follow_up):
        if follow_up.assignee:
            is_recurring = getattr(follow_up, 'is_recurring', False)
            title = f"New Recurring Follow-up Assigned" if is_recurring else f"New Follow-up Assigned"
            cls._send(
                company=follow_up.company,
                recipient=follow_up.assignee,
                notif_type=NotificationType.FOLLOW_UP_ASSIGNED,
                priority=Priority.HIGH,
                title=title,
                body=f"You have been assigned a {'recurring ' if is_recurring else ''}follow-up: '{follow_up.title}'.",
                obj=follow_up,
                send_email=True
            )

    # 16. Follow-up due today
    @classmethod
    def notify_follow_up_due_today(cls, follow_up):
        if follow_up.assignee:
            cls._send(
                company=follow_up.company,
                recipient=follow_up.assignee,
                notif_type=NotificationType.FOLLOW_UP_DUE_TODAY,
                priority=Priority.HIGH,
                title=f"Follow-up Due Today",
                body=f"Your follow-up '{follow_up.title}' is due today.",
                obj=follow_up,
                send_email=True
            )

    # 16. Follow-up rescheduled
    @classmethod
    def notify_follow_up_rescheduled(cls, follow_up):
        recipients = set()
        if follow_up.created_by:
            recipients.add(follow_up.created_by)
        # Fallback for manager if project exists
        if getattr(follow_up, 'project', None) and getattr(follow_up.project, 'manager', None):
            recipients.add(follow_up.project.manager)
            
        for recipient in recipients:
            cls._send(
                company=follow_up.company,
                recipient=recipient,
                notif_type=NotificationType.FOLLOW_UP_RESCHEDULED,
                priority=Priority.MEDIUM,
                title=f"Follow-up Rescheduled: {follow_up.title}",
                body=f"Follow-up '{follow_up.title}' has been rescheduled.",
                obj=follow_up,
                send_email=False
            )

    # 17. Follow-up overdue
    @classmethod
    def notify_follow_up_overdue(cls, follow_up):
        recipients = set()
        if follow_up.assignee:
            recipients.add(follow_up.assignee)
        if getattr(follow_up, 'project', None) and follow_up.project.owner:
            recipients.add(follow_up.project.owner)
            
        for recipient in recipients:
            cls._send(
                company=follow_up.company,
                recipient=recipient,
                notif_type=NotificationType.FOLLOW_UP_OVERDUE,
                priority=Priority.HIGH,
                title=f"Follow-up Overdue",
                body=f"Follow-up '{follow_up.title}' is overdue.",
                obj=follow_up,
                send_email=False
            )

    # 18. Follow-up completed
    @classmethod
    def notify_follow_up_completed(cls, follow_up):
        if follow_up.created_by:
            cls._send(
                company=follow_up.company,
                recipient=follow_up.created_by,
                notif_type=NotificationType.FOLLOW_UP_COMPLETED,
                priority=Priority.LOW,
                title=f"Follow-up Completed",
                body=f"Follow-up '{follow_up.title}' has been completed.",
                obj=follow_up,
                send_email=False
            )

    # 19. New comment on task
    @classmethod
    def notify_new_comment_resolved(cls, company, task, comment_text, author):
        recipients = set()
        if getattr(task, 'assignee', None) and task.assignee != author:
            recipients.add(task.assignee)
        if getattr(task, 'reviewer', None) and task.reviewer != author:
            recipients.add(task.reviewer)
        if getattr(task, 'project', None) and task.project.owner and task.project.owner != author:
            recipients.add(task.project.owner)
            
        for recipient in recipients:
            cls._send(
                company=company,
                recipient=recipient,
                notif_type=NotificationType.NEW_COMMENT,
                priority=Priority.LOW,
                title=f"New Comment on Task: {task.title}",
                body=f"A new comment was added to '{task.title}'.",
                obj=task,
                send_email=False
            )

    # 20. User @mentioned in comment
    @classmethod
    def notify_comment_mention(cls, company, task, mentioned_user):
        cls._send(
            company=company,
            recipient=mentioned_user,
            notif_type=NotificationType.COMMENT_MENTION,
            priority=Priority.MEDIUM,
            title=f"You were mentioned in a comment",
            body=f"You were mentioned in a comment on '{getattr(task, 'title', 'an item')}'.",
            obj=task,
            send_email=True
        )

    # 21. Project deadline approaching
    @classmethod
    def notify_project_deadline_approaching(cls, project):
        recipients = set()
        if project.owner:
            recipients.add(project.owner)
        # Notify Team
        for task in project.tasks.select_related('assignee'):
            if task.assignee:
                recipients.add(task.assignee)
                
        for recipient in recipients:
            cls._send(
                company=project.company,
                recipient=recipient,
                notif_type=NotificationType.PROJECT_DEADLINE_APPROACHING,
                priority=Priority.MEDIUM,
                title=f"Project Deadline Approaching: {project.name}",
                body=f"Project '{project.name}' is approaching its deadline in 7 days.",
                obj=project,
                send_email=False
            )

    # 21b. Project assigned to owner
    @classmethod
    def notify_project_assigned(cls, project, recipient=None):
        recipient = recipient or project.owner
        if recipient:
            cls._send(
                company=project.company,
                recipient=recipient,
                notif_type=NotificationType.PROJECT_ASSIGNED,
                priority=Priority.HIGH,
                title=f"New Project Assigned: {project.name}",
                body=f"You have been assigned as the owner of project [{project.code}] {project.name}.",
                obj=project,
                send_email=True
            )

    # 21c. Member added to project
    @classmethod
    def notify_project_member_added(cls, project, member):
        if member:
            cls._send(
                company=project.company,
                recipient=member,
                notif_type=NotificationType.PROJECT_ASSIGNED,
                priority=Priority.MEDIUM,
                title=f"Added to Project: {project.name}",
                body=f"You have been added as a team member on project [{project.code}] {project.name}.",
                obj=project,
                send_email=False
            )

    # 22. New ad-hoc task assigned
    @classmethod
    def notify_adhoc_task_assigned(cls, task):
        cls._send(
            company=task.company,
            recipient=task.assignee,
            notif_type=NotificationType.ADHOC_TASK_ASSIGNED,
            priority=Priority.HIGH,
            title=f"Ad-hoc Task Assigned: {task.title}",
            body=f"You have been assigned an ad-hoc task: {task.title}.",
            obj=task,
            send_email=True
        )

    # 23. Review pending more than 2 days
    @classmethod
    def notify_review_pending(cls, task):
        recipients = set()
        if getattr(task, 'reviewer', None):
            recipients.add(task.reviewer)
        if getattr(task, 'project', None) and task.project.owner:
            recipients.add(task.project.owner)
            
        for recipient in recipients:
            cls._send(
                company=task.company,
                recipient=recipient,
                notif_type=NotificationType.REVIEW_PENDING_REMINDER,
                priority=Priority.MEDIUM,
                title=f"Review Pending: {task.title}",
                body=f"Task '{task.title}' has been pending review for over 2 days.",
                obj=task,
                send_email=False
            )

    # 24. Subtask Waiting for Client
    @classmethod
    def notify_subtask_waiting_client(cls, subtask):
        if getattr(subtask, 'task', None) and subtask.task.project and subtask.task.project.owner:
            cls._send(
                company=subtask.company,
                recipient=subtask.task.project.owner,
                notif_type=NotificationType.SUBTASK_WAITING_CLIENT,
                priority=Priority.HIGH,
                title=f"Subtask Waiting for Client: {subtask.title}",
                body=f"Subtask '{subtask.title}' is waiting for client.",
                obj=subtask,
                send_email=False
            )
