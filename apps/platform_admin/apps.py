from django.apps import AppConfig


class PlatformAdminConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.platform_admin'
    label = 'platform_admin'
    verbose_name = 'Platform Admin'

    def ready(self):
        from django.db.models.signals import post_migrate
        from django.dispatch import receiver

        @receiver(post_migrate, dispatch_uid='platform_admin_purge_legacy_nutri')
        def _purge_legacy_after_migrate(sender, app_config, **kwargs):
            # Run once after shared/public migrate of tenants or platform_admin
            if app_config and app_config.name not in ('apps.tenants', 'apps.platform_admin'):
                return
            import os
            if os.environ.get('SKIP_LEGACY_SCHEMA_CLEANUP') == '1':
                return
            try:
                from apps.tenants.legacy_cleanup import purge_legacy_nutri_schemas
                purge_legacy_nutri_schemas()
            except Exception:
                pass
