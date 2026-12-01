from django.db.models import Q


def apply_progress_filter(qs, params, field='completion_percentage'):
    """Filter by ``progress_range`` (comma-separated ``min-max`` brackets, e.g. ``0-25,75-100``)
    or by the legacy exact ``progress`` value.

    Brackets are half-open (``min <= value < max``) so adjacent buckets never overlap; a bracket
    ending at 100 includes 100, and ``100-100`` matches only fully complete records.
    """
    raw_ranges = params.get('progress_range')
    if raw_ranges:
        condition = Q()
        for chunk in raw_ranges.split(','):
            try:
                low, high = (float(part) for part in chunk.strip().split('-', 1))
            except ValueError:
                continue
            if low > high:
                low, high = high, low
            if high >= 100:
                condition |= Q(**{f'{field}__gte': low, f'{field}__lte': 100})
            else:
                condition |= Q(**{f'{field}__gte': low, f'{field}__lt': high})
        return qs.filter(condition) if condition else qs

    progress = params.get('progress')
    if progress:
        return qs.filter(**{field: progress})
    return qs
