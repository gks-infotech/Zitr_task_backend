"""
Management command to backfill parent_series_id and occurrence_number=1
for existing recurring follow-ups that were created before the service existed.

Usage:
    python manage.py backfill_followup_series
"""
import logging
from django.core.management.base import BaseCommand

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Backfill parent_series_id for existing recurring FollowUps missing it.'

    def handle(self, *args, **options):
        from apps.follow_ups.models import FollowUp
        from apps.follow_ups.services import initialise_follow_up_series

        qs = FollowUp.objects.filter(
            is_recurring=True,
            recurrence_rule__isnull=False,
            parent_series_id__isnull=True,
        )

        total = qs.count()
        self.stdout.write(f'Found {total} recurring follow-up(s) missing parent_series_id.')

        fixed = 0
        errors = 0
        for fu in qs:
            try:
                initialise_follow_up_series(fu)
                fixed += 1
                self.stdout.write(
                    self.style.SUCCESS(f'  Initialised series for [{fu.follow_up_code}] {fu.title}')
                )
            except Exception as e:
                errors += 1
                self.stdout.write(
                    self.style.ERROR(f'  Error on [{fu.follow_up_code}]: {e}')
                )

        self.stdout.write(
            self.style.SUCCESS(
                f'\nDone. Initialised: {fixed}, Errors: {errors}'
            )
        )
