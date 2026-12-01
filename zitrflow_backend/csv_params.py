"""Helpers for CSV / multi-value query params used by list filters."""
from __future__ import annotations

from django.db.models import Q, QuerySet


def csv_values(raw) -> list[str]:
    if raw is None or raw == '':
        return []
    return [v.strip() for v in str(raw).split(',') if v.strip()]


def apply_id_in_filter(qs: QuerySet, field: str, raw) -> QuerySet:
    """Filter by FK/id field; supports single value or comma-separated IDs (__in)."""
    values = csv_values(raw)
    if not values:
        return qs
    if len(values) == 1:
        return qs.filter(**{field: values[0]})
    return qs.filter(**{f'{field}__in': values})


def apply_text_multi_filter(
    qs: QuerySet,
    field: str,
    raw,
    *,
    single_lookup: str = 'icontains',
    multi_lookup: str = 'iexact',
) -> QuerySet:
    """
    Text / name filters: one value keeps icontains; multiple values OR-match (iexact by default)
    so multi-select from dropdown options matches any selected item.
    """
    values = csv_values(raw)
    if not values:
        return qs
    if len(values) == 1:
        return qs.filter(**{f'{field}__{single_lookup}': values[0]})
    q = Q()
    for v in values:
        q |= Q(**{f'{field}__{multi_lookup}': v})
    return qs.filter(q)
