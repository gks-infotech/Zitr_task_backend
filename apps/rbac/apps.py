from django.apps import AppConfig


class RbacConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.rbac'
    label = 'rbac'
    verbose_name = 'Zitr Task RBAC'

    def ready(self):
        from . import signals  # noqa: F401
