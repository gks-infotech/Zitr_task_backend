from django.apps import AppConfig


class FollowUpsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.follow_ups'

    def ready(self):
        import apps.follow_ups.signals
