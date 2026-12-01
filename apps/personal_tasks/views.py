from rest_framework import status
from http.client import responses as HTTP_STATUS_CODES

from rest_framework import generics
import logging

from rest_framework import viewsets, status

from rest_framework.response import Response

from rest_framework.permissions import IsAuthenticated

from .models import PersonalTask

from .serializers import PersonalTaskListSerializer, PersonalTaskSerializer

logger = logging.getLogger(__name__)

class PersonalTaskListAPIView(generics.ListCreateAPIView):
    serializer_class = PersonalTaskSerializer
    permission_classes = [IsAuthenticated]

    def get_serializer_class(self):
        if self.request.method == 'GET':
            return PersonalTaskListSerializer
        return PersonalTaskSerializer

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx['include_recurrence'] = self.request.query_params.get('include_recurrence') == 'true'
        return ctx

    def get_queryset(self):
        return PersonalTask.objects.filter(user=self.request.user)
    def perform_create(self, serializer):
        try:
            serializer.save(user=self.request.user)
        except Exception as e:
            logger.error(f'Error in PersonalTaskViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

class PersonalTaskDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = PersonalTaskSerializer
    queryset = PersonalTask.objects.all()
    permission_classes = [IsAuthenticated]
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

