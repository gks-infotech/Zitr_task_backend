"""
Per-user locale preferences helpers.

Effective values = user override when set, else organization (company) defaults,
else hard-coded safe defaults.
"""
from typing import Dict, Optional, Tuple

DEFAULT_LOCALE = {
    'timezone': 'UTC',
    'currency': 'USD',
    'date_format': 'YYYY-MM-DD',
    'language': 'en',
}

LOCALE_KEYS = ('timezone', 'currency', 'date_format', 'language')

ALLOWED_DATE_FORMATS = {
    'YYYY-MM-DD',
    'DD/MM/YYYY',
    'MM/DD/YYYY',
    'DD MMM YYYY',
}

ALLOWED_CURRENCIES = {'USD', 'EUR', 'GBP', 'INR', 'AUD', 'AED'}

ALLOWED_LANGUAGES = {'en', 'en-gb', 'es', 'fr', 'de'}


def _clean_str(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def organization_locale_defaults(company) -> Dict[str, str]:
    return {
        'timezone': (getattr(company, 'timezone', None) or DEFAULT_LOCALE['timezone']),
        'currency': (getattr(company, 'currency', None) or DEFAULT_LOCALE['currency']),
        'date_format': (getattr(company, 'date_format', None) or DEFAULT_LOCALE['date_format']),
        'language': (getattr(company, 'language', None) or DEFAULT_LOCALE['language']),
    }


def user_locale_overrides(pref) -> Dict[str, Optional[str]]:
    if not pref:
        return {k: None for k in LOCALE_KEYS}
    return {
        'timezone': _clean_str(getattr(pref, 'timezone', None)),
        'currency': _clean_str(getattr(pref, 'currency', None)),
        'date_format': _clean_str(getattr(pref, 'date_format', None)),
        'language': _clean_str(getattr(pref, 'language', None)),
    }


def resolve_locale(pref, company) -> Dict[str, str]:
    org = organization_locale_defaults(company)
    overrides = user_locale_overrides(pref)
    return {
        key: (overrides[key] if overrides[key] is not None else org[key])
        for key in LOCALE_KEYS
    }


def validate_locale_payload(body: dict) -> Tuple[dict, Optional[str]]:
    """
    Validate partial locale update. Returns (cleaned_overrides, error_message).
    Empty string / null clears the override (fall back to org).
    """
    if not isinstance(body, dict):
        return {}, 'Invalid payload.'

    cleaned = {}
    for key in LOCALE_KEYS:
        if key not in body:
            continue
        raw = body.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            cleaned[key] = None
            continue
        value = str(raw).strip()
        if key == 'currency':
            value = value.upper()
            if value not in ALLOWED_CURRENCIES:
                return {}, f'Unsupported currency: {value}'
        elif key == 'date_format':
            if value not in ALLOWED_DATE_FORMATS:
                return {}, f'Unsupported date format: {value}'
        elif key == 'language':
            value = value.lower()
            if value not in ALLOWED_LANGUAGES:
                return {}, f'Unsupported language: {value}'
        elif key == 'timezone':
            if len(value) > 50:
                return {}, 'Timezone is too long.'
        cleaned[key] = value
    return cleaned, None
