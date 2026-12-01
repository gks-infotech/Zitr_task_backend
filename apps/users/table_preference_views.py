"""
Per-user table column preference API.
Preferences are always scoped to request.user — never shared across users.
"""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import UserTablePreference


class UserTablePreferenceListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        prefs = UserTablePreference.objects.filter(user=request.user).order_by('table_key')
        return Response({
            'results': [
                {
                    'id': str(p.id),
                    'table_key': p.table_key,
                    'columns': p.columns or [],
                    'updated_at': p.updated_at,
                }
                for p in prefs
            ]
        })


class UserTablePreferenceDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, table_key):
        pref = UserTablePreference.objects.filter(
            user=request.user, table_key=table_key
        ).first()
        if not pref:
            return Response({
                'table_key': table_key,
                'columns': [],
                'is_default': True,
            })
        return Response({
            'id': str(pref.id),
            'table_key': pref.table_key,
            'columns': pref.columns or [],
            'is_default': False,
            'updated_at': pref.updated_at,
        })

    def put(self, request, table_key):
        return self._upsert(request, table_key)

    def patch(self, request, table_key):
        return self._upsert(request, table_key)

    def _upsert(self, request, table_key):
        key = (table_key or '').strip().lower().replace(' ', '_')
        if not key:
            return Response({'detail': 'table_key is required.'}, status=status.HTTP_400_BAD_REQUEST)

        columns = request.data.get('columns')
        if not isinstance(columns, list):
            return Response({'detail': 'columns must be a list.'}, status=status.HTTP_400_BAD_REQUEST)

        cleaned = []
        for col in columns:
            if not isinstance(col, dict) or not col.get('id'):
                continue
            cleaned.append({
                'id': str(col['id']),
                'label': str(col.get('label') or col['id']),
                'visible': bool(col.get('visible', True)),
                'locked': bool(col.get('locked', False)),
            })

        pref, _created = UserTablePreference.objects.update_or_create(
            user=request.user,
            table_key=key,
            defaults={
                'company': getattr(request.user, 'company', None),
                'columns': cleaned,
            },
        )
        return Response({
            'id': str(pref.id),
            'table_key': pref.table_key,
            'columns': pref.columns or [],
            'is_default': False,
            'updated_at': pref.updated_at,
            'message': 'Table preferences saved.',
        })

    def delete(self, request, table_key):
        deleted, _ = UserTablePreference.objects.filter(
            user=request.user, table_key=table_key
        ).delete()
        return Response({
            'status': 'success',
            'deleted': deleted > 0,
            'table_key': table_key,
        })
