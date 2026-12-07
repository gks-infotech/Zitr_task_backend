"""Platform Admin HTTP surface (public schema).

Import urlpatterns by reference (do not snapshot with list(...)), so new
routes in apps.tenants.urls_platform are picked up on reload.
"""
from apps.tenants.urls_platform import urlpatterns  # noqa: F401
