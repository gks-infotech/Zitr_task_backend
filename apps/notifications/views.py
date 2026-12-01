from rest_framework import status
from http.client import responses as HTTP_STATUS_CODES

from rest_framework import generics
import logging

from rest_framework import viewsets, status

from rest_framework.decorators import action

from rest_framework.response import Response

from .models import Notification

from .serializers import NotificationSerializer

logger = logging.getLogger(__name__)

class NotificationListAPIView(generics.ListCreateAPIView):
    serializer_class = NotificationSerializer
    def get_queryset(self):
        return Notification.objects.filter(recipient=self.request.user)
    def list(self, request, *args, **kwargs):
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        response = super().list(request, *args, **kwargs)
        if isinstance(response.data, dict):
            response.data['unread_count'] = unread_count
        return Response({
            'data': response.data,
            'unread_count': unread_count,
            'status_code': status.HTTP_200_OK,
            'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]
        }, status=status.HTTP_200_OK)

class NotificationDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = NotificationSerializer
    queryset = Notification.objects.all()
    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} updated successfully.", 'status_code': status.HTTP_200_OK})
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response({'status': 'failed', 'message': str(first_error), 'status_code': status.HTTP_400_BAD_REQUEST})
        except Exception as e:
            return Response({'status': 'failed', 'error': str(e), 'message': f"Something went wrong while updating {self.__class__.__name__.replace('ViewSet', '')}.", 'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR})
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)

class NotificationMarkAllReadAPIView(generics.GenericAPIView):
    serializer_class = NotificationSerializer
    queryset = Notification.objects.all()
    def mark_all_read(self, request):
        try:
            Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
            return Response({'status': 'all marked read'})
        except Exception as e:
            logger.error(f'Error in NotificationViewSet.mark_all_read: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.mark_all_read(request, *args, **kwargs)

class NotificationMarkReadAPIView(generics.GenericAPIView):
    serializer_class = NotificationSerializer
    queryset = Notification.objects.all()
    def mark_read(self, request, pk=None):
        try:
            notification = self.get_object()
            notification.is_read = True
            notification.save()
            return Response({'status': 'marked read'})
        except Exception as e:
            logger.error(f'Error in NotificationViewSet.mark_read: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.mark_read(request, *args, **kwargs)
