# Soft-import Celery so Django can boot without Celery installed (e.g. local ERP-integrated mode).
try:
    from .celery import app as celery_app
except ImportError:  # pragma: no cover
    celery_app = None

__all__ = ('celery_app',)
