from rest_framework import status
from http.client import responses as HTTP_STATUS_CODES

from rest_framework import generics
'\nTenancy ViewSets — Company, Branch, Department, Team, Designation.\nAll writes are Admin-only. All reads are tenant-scoped.\n'

import logging

from rest_framework import viewsets, status

from rest_framework.decorators import action, api_view, permission_classes

from rest_framework.response import Response

from rest_framework.permissions import IsAuthenticated

from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Company, Branch, Department, Team, Designation

from .serializers import CompanySerializer, BranchSerializer, DepartmentSerializer, TeamSerializer, DesignationSerializer

from .permissions import IsCompanyAdmin, SameTenantPermission, ErpResourcePermission

logger = logging.getLogger(__name__)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def set_active_branch(request):
    """
    Validate and confirm an active branch selection for the session.
    Frontend also sends X-Branch-Id on subsequent requests.
    Body: { "branch_id": "<Zitr Task Branch UUID>" }
    """
    from apps.tenancy.branch_scope import attach_branch_context, parse_uuid, resolve_authorised_mirror_branches, branches_payload
    branch_id = parse_uuid(request.data.get('branch_id'))
    if not branch_id:
        raise ValidationError({'branch_id': 'A valid branch_id is required.'})
    request.META['HTTP_X_BRANCH_ID'] = str(branch_id)
    request._branch_context_ready = False
    try:
        attach_branch_context(request)
    except PermissionDenied:
        raise
    authorised = resolve_authorised_mirror_branches(request)
    allowed = {b.id for b in authorised}
    if branch_id not in allowed:
        raise PermissionDenied('Unauthorised branch selection.')
    request.active_branch_id = branch_id
    payload = branches_payload(request)
    payload['active_branch_id'] = str(branch_id)
    return Response(payload)

class CompanyListAPIView(generics.ListCreateAPIView):
    serializer_class = CompanySerializer
    permission_classes = [IsAuthenticated, SameTenantPermission]
    def get_queryset(self):
        user = self.request.user
        if user.is_authenticated and user.company:
            return Company.objects.filter(id=user.company_id)
        return Company.objects.none()
    def get_permissions(self):
        if self.request.method in ['PUT', 'PATCH']:
            return [IsAuthenticated(), IsCompanyAdmin()]
        return super().get_permissions()
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

class CompanyDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = CompanySerializer
    queryset = Company.objects.all()
    permission_classes = [IsAuthenticated, SameTenantPermission]

    def get_permissions(self):
        if self.request.method in ['PUT', 'PATCH', 'DELETE']:
            return [IsAuthenticated(), IsCompanyAdmin(), SameTenantPermission()]
        return super().get_permissions()

    def retrieve(self, request, *args, **kwargs):
        response = super().retrieve(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)
    def update(self, request, *args, **kwargs):
        try:
            partial = kwargs.pop('partial', False)
            instance = self.get_object()
            # Branding PATCH often sends only logo_url / colors — keep partial=True for PATCH
            if request.method == 'PATCH':
                partial = True
            serializer = self.get_serializer(instance, data=request.data, partial=partial)
            if serializer.is_valid():
                self.perform_update(serializer)
                instance.refresh_from_db()
                company_data = CompanySerializer(instance).data
                return Response(
                    {
                        **company_data,
                        'data': company_data,
                        'status': 'success',
                        'message': 'Company updated successfully.',
                        'status_code': status.HTTP_200_OK,
                    },
                    status=status.HTTP_200_OK,
                )
            first_error = next(iter(serializer.errors.values()))[0] if serializer.errors else 'Invalid data'
            return Response(
                {
                    'status': 'failed',
                    'message': str(first_error),
                    'status_code': status.HTTP_400_BAD_REQUEST,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except PermissionDenied:
            raise
        except ValidationError:
            raise
        except Exception as e:
            logger.error(f'Error in CompanyDetailAPIView.update: {e}')
            return Response(
                {
                    'status': 'failed',
                    'error': str(e),
                    'message': 'Something went wrong while updating company settings.',
                    'status_code': status.HTTP_500_INTERNAL_SERVER_ERROR,
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        self.perform_destroy(instance)
        return Response({'status': 'success', 'message': f"{self.__class__.__name__.replace('ViewSet', '')} deleted successfully.", 'status_code': status.HTTP_200_OK}, status=status.HTTP_200_OK)

class CompanyUpdateBrandingAPIView(generics.GenericAPIView):
    serializer_class = CompanySerializer
    queryset = Company.objects.all()
    permission_classes = [IsAuthenticated, SameTenantPermission]
    def update_branding(self, request, pk=None):
        """Update white-label branding fields."""
        try:
            company = self.get_object()
            allowed_fields = ['logo_url', 'primary_color', 'accent_color', 'project_label', 'task_label', 'stage_label', 'client_label', 'tagline']
            for field in allowed_fields:
                if field in request.data:
                    setattr(company, field, request.data[field])
            company.save()
            return Response(CompanySerializer(company).data)
        except Exception as e:
            logger.error(f'Error in CompanyViewSet.update_branding: {e}')
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    def post(self, request, *args, **kwargs):
        return self.update_branding(request, *args, **kwargs)


class BranchListAPIView(generics.ListCreateAPIView):
    serializer_class = BranchSerializer
    permission_classes = [IsAuthenticated, SameTenantPermission]
    def get_queryset(self):
        return Branch.objects.filter(company=self.request.user.company)
    def get_permissions(self):
        if self.request.method in ['POST', 'PUT', 'PATCH', 'DELETE']:
            return [IsAuthenticated(), IsCompanyAdmin()]
        return [IsAuthenticated()]
    def perform_create(self, serializer):
        try:
            serializer.save(company=self.request.user.company)
        except Exception as e:
            logger.error(f'Error in BranchViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

class BranchDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = BranchSerializer
    queryset = Branch.objects.all()
    permission_classes = [IsAuthenticated, SameTenantPermission]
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



class DepartmentListAPIView(generics.ListCreateAPIView):
    serializer_class = DepartmentSerializer
    permission_classes = [IsAuthenticated]
    def get_queryset(self):
        return Department.objects.filter(company=self.request.user.company)
    def get_permissions(self):
        if self.request.method in ['POST', 'PUT', 'PATCH', 'DELETE']:
            return [IsAuthenticated(), IsCompanyAdmin()]
        return [IsAuthenticated()]
    def perform_create(self, serializer):
        try:
            serializer.save(company=self.request.user.company)
        except Exception as e:
            logger.error(f'Error in DepartmentViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

class DepartmentDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DepartmentSerializer
    queryset = Department.objects.all()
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



class TeamListAPIView(generics.ListCreateAPIView):
    serializer_class = TeamSerializer
    permission_classes = [IsAuthenticated]
    def get_queryset(self):
        return Team.objects.filter(company=self.request.user.company)
    def get_permissions(self):
        if self.request.method in ['POST', 'PUT', 'PATCH', 'DELETE']:
            return [IsAuthenticated(), IsCompanyAdmin()]
        return [IsAuthenticated()]
    def perform_create(self, serializer):
        try:
            serializer.save(company=self.request.user.company)
        except Exception as e:
            logger.error(f'Error in TeamViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

class TeamDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = TeamSerializer
    queryset = Team.objects.all()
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



class DesignationListAPIView(generics.ListCreateAPIView):
    serializer_class = DesignationSerializer
    permission_classes = [IsAuthenticated]
    def get_queryset(self):
        return Designation.objects.filter(company=self.request.user.company)
    def get_permissions(self):
        if self.request.method in ['POST', 'PUT', 'PATCH', 'DELETE']:
            return [IsAuthenticated(), IsCompanyAdmin()]
        return [IsAuthenticated()]
    def perform_create(self, serializer):
        try:
            serializer.save(company=self.request.user.company)
        except Exception as e:
            logger.error(f'Error in DesignationViewSet.perform_create: {e}')
            raise e
    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        return Response({'data': response.data, 'status_code': status.HTTP_200_OK, 'status_text': HTTP_STATUS_CODES[status.HTTP_200_OK]}, status=status.HTTP_200_OK)

class DesignationDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DesignationSerializer
    queryset = Designation.objects.all()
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

