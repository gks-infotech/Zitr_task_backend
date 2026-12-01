import re
from django.db.models.functions import Lower, Replace
from django.db.models import Value
from rest_framework import serializers

NAME_REQUIRES_ALNUM_MSG = 'Name must contain at least one letter or number.'
HOURS_NEGATIVE_MSG = 'Hours cannot be negative.'


def validate_non_negative_hours(value, field_label='Hours'):
    """Reject negative hour values (None / blank allowed)."""
    if value is None or value == '':
        return value
    try:
        from decimal import Decimal
        num = Decimal(str(value))
    except Exception:
        raise serializers.ValidationError(f'{field_label} must be a valid number.')
    if num < 0:
        raise serializers.ValidationError(HOURS_NEGATIVE_MSG)
    return value


def validate_name_has_letter_or_number(value, error_message=NAME_REQUIRES_ALNUM_MSG):
    """Reject names that are empty or made up only of special characters / whitespace."""
    if value is None:
        raise serializers.ValidationError(error_message)
    text = str(value).strip()
    if not text or not re.search(r'[A-Za-z0-9]', text):
        raise serializers.ValidationError(error_message)
    return text


def validate_unique_name_ignore_space_case(model, field_name, value, instance, company, error_message="This name already exists."):
    """
    Validates that a field is unique within a company, ignoring case and spaces.
    """
    if not value:
        raise serializers.ValidationError(f"{field_name.capitalize()} cannot be empty or blank.")

    # Remove all spaces and convert to lowercase for comparison
    qs = model.objects.annotate(
        normalized_field=Replace(Lower(field_name), Value(' '), Value(''))
    ).filter(
        normalized_field=value.replace(" ", "").lower(),
        company=company
    )

    if hasattr(model, "is_deleted"):
        qs = qs.filter(is_deleted=False)

    if instance:
        qs = qs.exclude(pk=instance.pk)

    if qs.exists():
        raise serializers.ValidationError(error_message)

    return value.strip()
