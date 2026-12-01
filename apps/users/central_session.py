"""Ask User Module whether an access JWT was revoked by central logout."""
from __future__ import annotations

import hashlib
import logging
import time

from django.conf import settings

logger = logging.getLogger(__name__)

_CACHE: dict[str, tuple[float, bool]] = {}
_TTL = 20.0


def central_access_revoked(raw_token: str | bytes | None) -> bool:
    if not raw_token:
        return False
    if isinstance(raw_token, bytes):
        raw_token = raw_token.decode('utf-8', errors='replace')
    raw_token = raw_token.strip()
    if not raw_token:
        return False

    key = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()
    now = time.time()
    cached = _CACHE.get(key)
    if cached and cached[0] > now:
        return cached[1]

    base = (
        getattr(settings, 'CENTRAL_AUTH_INTERNAL_URL', None)
        or getattr(settings, 'CENTRAL_AUTH_URL', None)
        or ''
    ).rstrip('/')
    revoked = False
    if base:
        try:
            from apps.tenancy.http_unix import http_json
            data = http_json(
                base,
                'POST',
                '/api/platform/auth/token-status/',
                payload={'access': raw_token},
                timeout=3,
            )
            if isinstance(data, dict) and data.get('revoked') is True:
                revoked = True
        except Exception:
            logger.debug('Central token-status check failed; allowing locally valid JWT', exc_info=True)

    _CACHE[key] = (now + _TTL, revoked)
    if len(_CACHE) > 512:
        expired = [k for k, (exp, _) in _CACHE.items() if exp <= now]
        for k in expired:
            _CACHE.pop(k, None)
    return revoked
