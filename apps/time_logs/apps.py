from django.apps import AppConfig


class TimeLogsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.time_logs'

    def ready(self):
        import apps.time_logs.signals
