from django.db.models.signals import post_migrate
from django.dispatch import receiver


@receiver(post_migrate)
def seed_rbac_after_migrate(sender, app_config, **kwargs):
    """Seed role/permission defaults after rbac migrations.

    On public (shared) migrate, django-tenants records TENANT_APPS migrations as
    no-ops but still emits post_migrate. RBAC tables only exist in tenant schemas,
    so seeding must be skipped on the public schema.
    """
    if app_config.name != 'apps.rbac':
        return

    from django.db import connection
    from django_tenants.utils import get_public_schema_name

    schema = getattr(connection, 'schema_name', None) or get_public_schema_name()
    if schema == get_public_schema_name():
        return

    # Tables may still be absent if this schema has not finished tenant migrate
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('rbac_permission')")
        if cursor.fetchone()[0] is None:
            return

    from .services import seed_role_permission_defaults
    seed_role_permission_defaults()
