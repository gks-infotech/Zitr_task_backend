"""
Base model mixins for Zitr Task
"""
import uuid
from django.db import models


class TimestampedModel(models.Model):
    """Abstract base model with UUID primary key and timestamps."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantScopedQuerySet(models.QuerySet):
    """QuerySet that filters by company_id — tenancy enforcement."""
    def for_company(self, company_id):
        return self.filter(company_id=company_id)


class TenantScopedManager(models.Manager):
    """Manager that returns tenancy-scoped queryset."""
    def get_queryset(self):
        return TenantScopedQuerySet(self.model, using=self._db)

    def for_company(self, company_id):
        return self.get_queryset().for_company(company_id)
