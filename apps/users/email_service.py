"""
SMTP email helpers for standalone auth flows (password reset, etc.).

Credentials come from Django settings / environment — never hardcode secrets here.
"""
from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.core.mail import send_mail
from django.utils.html import escape

logger = logging.getLogger(__name__)


def frontend_base_url() -> str:
    """Public web app origin used in emailed links (local or live)."""
    raw = (
        getattr(settings, 'FRONTEND_URL', None)
        or getattr(settings, 'PUBLIC_APP_URL', None)
        or ''
    )
    return str(raw).strip().rstrip('/') or 'http://localhost:3000'


def build_password_reset_url(
    uid: str,
    token: str,
    *,
    request=None,
    tenant=None,
) -> str:
    base = frontend_base_url()
    params = {'mode': 'reset', 'uid': uid, 'token': token}

    schema_name = getattr(tenant, 'schema_name', '') if tenant is not None else ''
    if schema_name and schema_name != 'public':
        params['org'] = schema_name

    # Preserve the tenant subdomain origin (e.g. http://raga.localhost:3012 or
    # https://amarpvtltd.dev-zitrtask.onzitr.com) so clicking the emailed link
    # lands back on the right company schema.
    if request is not None:
        origin = (request.META.get('HTTP_ORIGIN') or '').strip().rstrip('/')
        if origin.startswith(('http://', 'https://')):
            base = origin
        else:
            tenant_host = (request.META.get('HTTP_X_TENANT_HOST') or '').strip().split(':')[0].lower()
            if tenant_host:
                parsed = urlparse(base)
                scheme = parsed.scheme or 'https'
                port = f':{parsed.port}' if parsed.port else ''
                base = f'{scheme}://{tenant_host}{port}'

    query = urlencode(params)
    return f'{base}/login?{query}'


def email_configured() -> bool:
    host = (getattr(settings, 'EMAIL_HOST', None) or '').strip()
    user = (getattr(settings, 'EMAIL_HOST_USER', None) or '').strip()
    password = (getattr(settings, 'EMAIL_HOST_PASSWORD', None) or '').strip()
    return bool(host and user and password)


def send_password_reset_email(*, to_email: str, reset_url: str, user_name: Optional[str] = None) -> bool:
    """
    Send a password-reset email via the configured SMTP backend.
    Returns True on success, False on failure (caller should log / fall back).
    """
    if not email_configured():
        logger.warning('Password reset email skipped — EMAIL_* SMTP settings are incomplete')
        return False

    display = (user_name or '').strip() or 'there'
    from_email = (
        getattr(settings, 'DEFAULT_FROM_EMAIL', None)
        or getattr(settings, 'EMAIL_HOST_USER', None)
        or 'noreply@zitr.task'
    )
    subject = 'Reset your Zitr Task password'
    safe_url = escape(reset_url)
    safe_name = escape(display)

    text_body = (
        f'Hi {display},\n\n'
        'We received a request to reset your Zitr Task password.\n\n'
        f'Open this link to choose a new password:\n{reset_url}\n\n'
        'If you did not request this, you can ignore this email. '
        'The link expires after you reset your password or when it becomes invalid.\n\n'
        '— Zitr Task'
    )
    html_body = f"""<!DOCTYPE html>
<html>
<body style="font-family:Segoe UI,Arial,sans-serif;line-height:1.5;color:#0f172a;background:#f8fafc;padding:24px;">
  <div style="max-width:520px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:28px;">
    <h1 style="margin:0 0 12px;font-size:20px;color:#0A2F28;">Reset your password</h1>
    <p style="margin:0 0 16px;">Hi {safe_name},</p>
    <p style="margin:0 0 20px;">We received a request to reset your Zitr Task password. Use the button below to continue.</p>
    <p style="margin:0 0 24px;">
      <a href="{safe_url}"
         style="display:inline-block;background:#0D463A;color:#ffffff;text-decoration:none;padding:12px 18px;border-radius:8px;font-weight:600;">
        Choose a new password
      </a>
    </p>
    <p style="margin:0 0 8px;font-size:13px;color:#64748b;">Or paste this link into your browser:</p>
    <p style="margin:0 0 20px;font-size:12px;word-break:break-all;color:#334155;">{safe_url}</p>
    <p style="margin:0;font-size:12px;color:#94a3b8;">If you did not request this, you can ignore this email.</p>
  </div>
</body>
</html>"""

    try:
        sent = send_mail(
            subject=subject,
            message=text_body,
            from_email=from_email,
            recipient_list=[to_email],
            html_message=html_body,
            fail_silently=False,
        )
        ok = bool(sent)
        if ok:
            logger.info('Password reset email sent to %s', to_email)
        else:
            logger.error('Password reset email returned 0 for %s', to_email)
        return ok
    except Exception:
        logger.exception('Failed to send password reset email to %s', to_email)
        return False
