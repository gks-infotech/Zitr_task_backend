"""
HTTP helpers for service-to-service calls (supports gunicorn unix sockets).
"""
from __future__ import annotations

import http.client
import json
import logging
import socket
import ssl
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


def _internal_host_header() -> Optional[str]:
    """
    Host header for unix-socket / loopback calls to User service.
    User service resolves the public schema from PUBLIC_TENANT_DOMAIN.
    """
    try:
        from django.conf import settings
    except Exception:
        return None

    explicit = (getattr(settings, 'CENTRAL_AUTH_INTERNAL_HOST', None) or '').strip()
    if explicit:
        return explicit.split(':')[0].lower()

    central = (getattr(settings, 'CENTRAL_AUTH_URL', None) or '').strip()
    if central.startswith('http'):
        from urllib.parse import urlparse
        host = (urlparse(central).hostname or '').strip().lower()
        if host:
            return host
    return None


def _parse_unix_socket(base: str) -> Optional[str]:
    raw = (base or '').strip()
    if not raw:
        return None
    if raw.startswith('unix:'):
        path = raw[len('unix:'):]
        if path.startswith('//'):
            path = path[1:]
        return path or None
    if raw.startswith('http+unix://'):
        path = raw[len('http+unix://'):]
        if not path.startswith('/'):
            path = '/' + path
        return path
    if raw.startswith('/') and raw.endswith('.sock'):
        return raw
    return None


def _unix_request(
    sock_path: str,
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    body: bytes | None = None,
    timeout: int = 15,
) -> tuple[int, str]:
    class UnixHTTPConnection(http.client.HTTPConnection):
        def __init__(self, unix_path: str, timeout: int = 15):
            super().__init__('localhost', timeout=timeout)
            self.unix_path = unix_path

        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(self.timeout)
            self.sock.connect(self.unix_path)

    if not path.startswith('/'):
        path = '/' + path
    conn = UnixHTTPConnection(sock_path, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        raw = resp.read().decode('utf-8', errors='replace')
        return resp.status, raw
    finally:
        conn.close()


def http_json(
    base: str,
    method: str,
    path: str,
    *,
    headers: dict | None = None,
    payload: dict | None = None,
    timeout: int = 15,
) -> dict | None:
    base = (base or '').rstrip('/')
    if not path.startswith('/'):
        path = '/' + path

    hdrs = dict(headers or {})
    body = None
    if payload is not None:
        body = json.dumps(payload).encode('utf-8')
        hdrs.setdefault('Content-Type', 'application/json')

    sock = _parse_unix_socket(base)
    if sock:
        host = _internal_host_header()
        if host:
            hdrs.setdefault('Host', host)
        try:
            status, raw = _unix_request(
                sock, method.upper(), path, headers=hdrs, body=body, timeout=timeout,
            )
            if status >= 400:
                logger.error('Unix HTTP %s %s → %s: %s', method, sock + path, status, raw[:500])
                return None
            return json.loads(raw) if raw else {}
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.exception('Unix HTTP failed %s %s: %s', method, sock + path, exc)
            return None

    url = f'{base}{path}'
    req = Request(url, data=body, headers=hdrs, method=method.upper())
    try:
        ctx = ssl.create_default_context() if url.startswith('https://') else None
        with urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode('utf-8')
        return json.loads(raw) if raw else {}
    except HTTPError as exc:
        err_body = ''
        try:
            err_body = exc.read().decode('utf-8', errors='replace')[:500]
        except Exception:
            pass
        logger.exception('HTTP %s for %s: %s', exc.code, url, err_body)
        return None
    except (URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
        logger.exception('HTTP request failed %s: %s', url, exc)
        return None
