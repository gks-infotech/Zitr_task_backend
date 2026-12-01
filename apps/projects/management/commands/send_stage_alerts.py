from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta
from apps.projects.models import StageInstance
from apps.notifications.models import Notification, NotificationType

class Command(BaseCommand):
    help = 'Sends stage deadline alerts (3 days before and overdue)'

    def handle(self, *args, **kwargs):
        today = timezone.now().date()
        warning_date = today + timedelta(days=3)

        active_stages = StageInstance.objects.exclude(status='completed')
        alerts_sent = 0

        for stage in active_stages:
            if not stage.planned_end_date:
                continue
                
            trigger = None
            body = ""
            if stage.planned_end_date == warning_date:
                trigger = 'reminder'
                body = f"Reminder: Stage '{stage.name}' is due in 3 days."
            elif stage.planned_end_date < today:
                trigger = 'overdue'
                overdue_days = (today - stage.planned_end_date).days
                body = f"Overdue: Stage '{stage.name}' is overdue by {overdue_days} days."
                
            if trigger:
                existing = Notification.objects.filter(
                    object_type__in=['stage', 'StageInstance'],
                    object_id=stage.id,
                    notif_type=NotificationType.STAGE_DEADLINE_ALERT,
                    body=body
                ).exists()
                
                if not existing:
                    Notification.objects.create(
                        company=stage.company,
                        recipient=stage.project.owner,
                        notif_type=NotificationType.STAGE_DEADLINE_ALERT,
                        title=f"Stage Deadline Alert: {stage.project.name}",
                        body=body,
                        object_type='stage',
                        object_id=stage.id
                    )
                    alerts_sent += 1

        self.stdout.write(self.style.SUCCESS(f"Successfully sent {alerts_sent} stage deadline alerts."))
