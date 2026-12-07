"""
Create / update a PlatformAdmin in the public schema.

  python manage.py bootstrap_platform_admin --email ananthu.r@gksinfotech.com --password '...'
"""
from django.core.management.base import BaseCommand

from apps.tenants.models import PlatformAdmin
from apps.tenants.services import activate_public


class Command(BaseCommand):
    help = 'Bootstrap a PlatformAdmin account in the public schema'

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)
        parser.add_argument('--password', required=True)
        parser.add_argument('--name', default='Platform Admin')

    def handle(self, *args, **options):
        activate_public()
        email = options['email'].strip().lower()
        admin, created = PlatformAdmin.objects.get_or_create(
            email=email,
            defaults={'name': options['name'], 'is_active': True, 'is_superadmin': True},
        )
        admin.name = options['name'] or admin.name
        admin.is_active = True
        admin.set_password(options['password'])
        admin.save()
        verb = 'Created' if created else 'Updated'
        self.stdout.write(self.style.SUCCESS(f'{verb} PlatformAdmin {admin.email}'))
