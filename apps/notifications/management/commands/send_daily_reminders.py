from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta

from apps.tasks.models import Task, TaskStatus
from apps.projects.models import StageInstance, Project
from apps.follow_ups.models import FollowUp
from apps.notifications.services import NotificationService
from apps.notifications.models import Notification, NotificationType

class Command(BaseCommand):
    help = 'Sends daily reminders for overdue and upcoming tasks/stages/projects/follow-ups'

    def handle(self, *args, **kwargs):
        today = timezone.localdate()
        tomorrow = today + timedelta(days=1)
        in_3_days = today + timedelta(days=3)
        in_7_days = today + timedelta(days=7)
        two_days_ago = timezone.now() - timedelta(days=2)
        
        self.stdout.write("Starting daily reminders...")

        def _already_sent(notif_type, obj_id):
            return Notification.objects.filter(
                notif_type=notif_type, 
                object_id=obj_id, 
                created_at__date=today
            ).exists()

        # 1. Tasks Due Tomorrow
        tasks_due_tomorrow = Task.objects.filter(due_date=tomorrow).exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED])
        for task in tasks_due_tomorrow:
            if not _already_sent(NotificationType.TASK_DUE_TOMORROW, task.id):
                NotificationService.notify_task_due_tomorrow(task)

        # 2. Tasks Overdue
        tasks_overdue = Task.objects.filter(due_date__lt=today).exclude(status__in=[TaskStatus.COMPLETED, TaskStatus.CANCELLED])
        for task in tasks_overdue:
            if not _already_sent(NotificationType.TASK_OVERDUE, task.id):
                NotificationService.notify_task_overdue(task)

        # 3. Stage Approaching Deadline (3 days)
        stages_approaching = StageInstance.objects.filter(planned_end_date=in_3_days).exclude(status='completed')
        for stage in stages_approaching:
            if not _already_sent(NotificationType.STAGE_DEADLINE_APPROACHING, stage.id):
                NotificationService.notify_stage_deadline_approaching(stage)

        # 4. Stage Overdue
        stages_overdue = StageInstance.objects.filter(planned_end_date__lt=today).exclude(status='completed')
        for stage in stages_overdue:
            if not _already_sent(NotificationType.STAGE_OVERDUE, stage.id):
                NotificationService.notify_stage_overdue(stage)

        # 5. Follow-ups Due Today
        follow_ups_due = FollowUp.objects.filter(due_date=today).exclude(status='completed')
        for fu in follow_ups_due:
            if not _already_sent(NotificationType.FOLLOW_UP_DUE_TODAY, fu.id):
                NotificationService.notify_follow_up_due_today(fu)

        # 6. Follow-ups Overdue
        follow_ups_overdue = FollowUp.objects.filter(due_date__lt=today).exclude(status='completed')
        for fu in follow_ups_overdue:
            if not _already_sent(NotificationType.FOLLOW_UP_OVERDUE, fu.id):
                NotificationService.notify_follow_up_overdue(fu)

        # 7. Project Deadline Approaching (7 days)
        projects_approaching = Project.objects.filter(planned_end_date=in_7_days).exclude(status='completed')
        for project in projects_approaching:
            if not _already_sent(NotificationType.PROJECT_DEADLINE_APPROACHING, project.id):
                NotificationService.notify_project_deadline_approaching(project)

        # 8. Review Pending > 2 Days
        reviews_pending = Task.objects.filter(status=TaskStatus.UNDER_REVIEW, updated_at__lt=two_days_ago)
        for task in reviews_pending:
            if not _already_sent(NotificationType.REVIEW_PENDING_REMINDER, task.id):
                NotificationService.notify_review_pending(task)

        self.stdout.write(self.style.SUCCESS('Successfully sent daily reminders'))
