"""
Per-user UI preferences API (terminology + locale + aggregate bootstrap).

Identity is ALWAYS taken from request.user — never from client body.
Scoped by user (+ company stamp for tenant isolation).
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .locale_preferences import (
    LOCALE_KEYS,
    organization_locale_defaults,
    resolve_locale,
    user_locale_overrides,
    validate_locale_payload,
)
from .models import UserPreference, UserTablePreference
from .project_defaults_preferences import (
    resolve_default_project_priority,
    resolve_project_defaults,
    validate_project_defaults_payload,
)
from .task_defaults_preferences import (
    resolve_default_task_priority,
    resolve_task_defaults,
    validate_task_defaults_payload,
)
from .sidebar_layout_preferences import (
    resolve_sidebar_layout,
    validate_sidebar_layout_payload,
)
from .terminology import merge_terminology, validate_and_normalize_terminology


def _get_or_none_prefs(user):
    return UserPreference.objects.filter(user=user).first()


def _locale_payload(user, pref=None):
    pref = pref if pref is not None else _get_or_none_prefs(user)
    company = getattr(user, 'company', None)
    resolved = resolve_locale(pref, company)
    overrides = user_locale_overrides(pref)
    return {
        **resolved,
        'overrides': overrides,
        'organization_defaults': organization_locale_defaults(company),
        'updated_at': pref.updated_at if pref else None,
        'user_id': str(user.id),
    }


def _project_defaults_payload(user, pref=None):
    pref = pref if pref is not None else _get_or_none_prefs(user)
    project_defaults = resolve_project_defaults(pref)
    return {
        'project_defaults': project_defaults,
        'default_project_priority': resolve_default_project_priority(pref),
        'updated_at': pref.updated_at if pref else None,
        'user_id': str(user.id),
    }


def _task_defaults_payload(user, pref=None):
    pref = pref if pref is not None else _get_or_none_prefs(user)
    task_defaults = resolve_task_defaults(pref)
    return {
        'task_defaults': task_defaults,
        'default_task_priority': resolve_default_task_priority(pref),
        'updated_at': pref.updated_at if pref else None,
        'user_id': str(user.id),
    }


def _sidebar_layout_payload(user, pref=None):
    pref = pref if pref is not None else _get_or_none_prefs(user)
    return {
        'sidebar_layout': resolve_sidebar_layout(pref),
        'updated_at': pref.updated_at if pref else None,
        'user_id': str(user.id),
    }


class UserPreferencesBootstrapAPIView(APIView):
    """GET aggregate preferences for web/mobile cold start.

    Also accepts PATCH/PUT with a `locale` object (or flat locale keys) so
    older frontends / gateways that only know `/preferences/` can still save.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        pref = _get_or_none_prefs(request.user)
        terminology = merge_terminology(pref.terminology if pref else {})
        tables = UserTablePreference.objects.filter(user=request.user).order_by('table_key')
        locale = _locale_payload(request.user, pref)
        project_defaults = _project_defaults_payload(request.user, pref)
        task_defaults = _task_defaults_payload(request.user, pref)
        sidebar_layout = _sidebar_layout_payload(request.user, pref)
        return Response({
            'terminology': terminology,
            'terminology_updated_at': pref.updated_at if pref else None,
            'terminology_is_default': not pref or not (pref.terminology or {}),
            'locale': locale,
            'project_defaults': project_defaults,
            'task_defaults': task_defaults,
            'sidebar_layout': sidebar_layout,
            'table_preferences': [
                {
                    'table_key': t.table_key,
                    'columns': t.columns or [],
                    'updated_at': t.updated_at,
                }
                for t in tables
            ],
        })

    def put(self, request):
        return self._patch_locale(request)

    def patch(self, request):
        return self._patch_locale(request)

    def _patch_locale(self, request):
        """Delegate locale writes to the same upsert used by /preferences/locale/."""
        body = request.data if isinstance(request.data, dict) else {}
        # Prefer nested locale; otherwise treat body as locale fields
        if isinstance(body.get('locale'), dict) or any(k in body for k in LOCALE_KEYS):
            locale_view = UserLocalePreferenceAPIView()
            locale_view.request = request
            locale_view.format_kwarg = getattr(self, 'format_kwarg', None)
            return locale_view._upsert(request)
        return Response(
            {
                'detail': 'No locale fields provided. Send { "locale": { ... } } or flat locale keys.',
                'message': 'No locale fields provided.',
            },
            status=status.HTTP_400_BAD_REQUEST,
        )


class UserLocalePreferenceAPIView(APIView):
    """
    GET / PUT / PATCH current user's locale preferences only
    (timezone, currency, date_format, language).

    Never writes to Company / organization settings.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_locale_payload(request.user))

    def put(self, request):
        return self._upsert(request)

    def patch(self, request):
        return self._upsert(request)

    def _upsert(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        # Accept either flat body or { locale: {...} }
        incoming = body.get('locale') if isinstance(body.get('locale'), dict) else body
        cleaned, error = validate_locale_payload(incoming)
        if error:
            return Response({'detail': error, 'message': error}, status=status.HTTP_400_BAD_REQUEST)
        if not cleaned:
            return Response(
                {'detail': 'No locale fields provided.', 'message': 'No locale fields provided.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            pref = _get_or_none_prefs(request.user)
            defaults = {
                'company': getattr(request.user, 'company', None),
            }
            # Preserve existing terminology when creating the row
            if not pref:
                defaults['terminology'] = {}

            for key in LOCALE_KEYS:
                if key in cleaned:
                    defaults[key] = cleaned[key]

            pref, _created = UserPreference.objects.update_or_create(
                user=request.user,
                defaults=defaults,
            )
            # update_or_create with partial defaults does not clear unspecified locale keys —
            # apply cleaned fields explicitly so PATCH semantics are correct.
            for key, value in cleaned.items():
                setattr(pref, key, value)
            pref.company = getattr(request.user, 'company', None)
            pref.save()
        except Exception as exc:
            # Unapplied migration (missing locale columns) → clear guidance for ops
            err_name = type(exc).__name__
            if err_name in ('ProgrammingError', 'OperationalError') or 'timezone' in str(exc).lower():
                return Response(
                    {
                        'detail': (
                            'Locale preference columns are missing. '
                            'Run migrations: python manage.py migrate users'
                        ),
                        'message': (
                            'Locale preference columns are missing. '
                            'Run migrations: python manage.py migrate users'
                        ),
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            raise

        return Response({
            **_locale_payload(request.user, pref),
            'message': 'Locale preferences saved.',
        })


class UserProjectDefaultsPreferenceAPIView(APIView):
    """
    GET / PUT / PATCH current user's Project Defaults
    (including default_project_priority).

    Never writes to Company / organization settings or other users.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_project_defaults_payload(request.user))

    def put(self, request):
        return self._upsert(request)

    def patch(self, request):
        return self._upsert(request)

    def _upsert(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        cleaned, error = validate_project_defaults_payload(body)
        if error:
            return Response({'detail': error, 'message': error}, status=status.HTTP_400_BAD_REQUEST)

        pref = _get_or_none_prefs(request.user)
        existing = dict(pref.project_defaults or {}) if pref else {}
        existing.update(cleaned)

        priority = str(existing.get('priority') or 'medium').lower()
        defaults = {
            'company': getattr(request.user, 'company', None),
            'project_defaults': existing,
            'default_project_priority': priority,
        }
        if not pref:
            defaults['terminology'] = {}

        pref, _created = UserPreference.objects.update_or_create(
            user=request.user,
            defaults=defaults,
        )
        pref.project_defaults = existing
        pref.default_project_priority = priority
        pref.company = getattr(request.user, 'company', None)
        pref.save(update_fields=[
            'project_defaults',
            'default_project_priority',
            'company',
            'updated_at',
        ])

        return Response({
            **_project_defaults_payload(request.user, pref),
            'message': 'Project defaults saved.',
        })


class UserTaskDefaultsPreferenceAPIView(APIView):
    """
    GET / PUT / PATCH current user's Task Preferences
    (including default_task_priority).

    Never writes to Company / organization settings or other users.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_task_defaults_payload(request.user))

    def put(self, request):
        return self._upsert(request)

    def patch(self, request):
        return self._upsert(request)

    def _upsert(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        cleaned, error = validate_task_defaults_payload(body)
        if error:
            return Response({'detail': error, 'message': error}, status=status.HTTP_400_BAD_REQUEST)

        pref = _get_or_none_prefs(request.user)
        existing = dict(pref.task_defaults or {}) if pref else {}
        existing.update(cleaned)

        priority = str(existing.get('priority') or 'medium').lower()
        defaults = {
            'company': getattr(request.user, 'company', None),
            'task_defaults': existing,
            'default_task_priority': priority,
        }
        if not pref:
            defaults['terminology'] = {}

        pref, _created = UserPreference.objects.update_or_create(
            user=request.user,
            defaults=defaults,
        )
        pref.task_defaults = existing
        pref.default_task_priority = priority
        pref.company = getattr(request.user, 'company', None)
        pref.save(update_fields=[
            'task_defaults',
            'default_task_priority',
            'company',
            'updated_at',
        ])

        return Response({
            **_task_defaults_payload(request.user, pref),
            'message': 'Task preferences saved.',
        })


class UserSidebarLayoutPreferenceAPIView(APIView):
    """
    GET / PUT / PATCH current user's sidebar layout
    (section item order + visibility).

    Never writes to Company / organization settings or other users.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(_sidebar_layout_payload(request.user))

    def put(self, request):
        return self._upsert(request)

    def patch(self, request):
        return self._upsert(request)

    def _upsert(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        cleaned, error = validate_sidebar_layout_payload(body)
        if error:
            return Response({'detail': error, 'message': error}, status=status.HTTP_400_BAD_REQUEST)

        defaults = {
            'company': getattr(request.user, 'company', None),
            'sidebar_layout': cleaned,
        }
        pref = _get_or_none_prefs(request.user)
        if not pref:
            defaults['terminology'] = {}

        pref, _created = UserPreference.objects.update_or_create(
            user=request.user,
            defaults=defaults,
        )
        pref.sidebar_layout = cleaned
        pref.company = getattr(request.user, 'company', None)
        pref.save(update_fields=['sidebar_layout', 'company', 'updated_at'])

        return Response({
            **_sidebar_layout_payload(request.user, pref),
            'message': 'Sidebar layout saved.',
        })


class UserTerminologyPreferenceAPIView(APIView):
    """GET / PUT current user's terminology map only."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        pref = _get_or_none_prefs(request.user)
        terminology = merge_terminology(pref.terminology if pref else {})
        return Response({
            'terminology': terminology,
            'updated_at': pref.updated_at if pref else None,
            'is_default': not pref or not (pref.terminology or {}),
        })

    def put(self, request):
        return self._upsert(request)

    def patch(self, request):
        return self._upsert(request)

    def _upsert(self, request):
        # Ignore any client-supplied user_id / company_id — auth token only.
        body = request.data if isinstance(request.data, dict) else {}
        incoming = body.get('terminology', body)
        cleaned, error = validate_and_normalize_terminology(incoming)
        if error:
            return Response({'detail': error}, status=status.HTTP_400_BAD_REQUEST)

        pref = _get_or_none_prefs(request.user)
        existing = dict(pref.terminology or {}) if pref else {}
        # Merge partial update onto existing stored overrides
        existing.update(cleaned)
        # Normalize full map for storage (only non-default optional — store full for simplicity)
        stored = merge_terminology(existing)

        pref, _created = UserPreference.objects.update_or_create(
            user=request.user,
            defaults={
                'company': getattr(request.user, 'company', None),
                'terminology': stored,
            },
        )
        return Response({
            'terminology': merge_terminology(pref.terminology),
            'updated_at': pref.updated_at,
            'is_default': False,
            'message': 'Terminology preferences saved.',
        })
