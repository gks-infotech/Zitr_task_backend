from django.db.models.signals import post_migrate
from django.dispatch import receiver


@receiver(post_migrate)
def seed_rbac_after_migrate(sender, app_config, **kwargs):
    if app_config.name != 'apps.rbac':
        return
    from .services import seed_role_permission_defaults
    seed_role_permission_defaults()
