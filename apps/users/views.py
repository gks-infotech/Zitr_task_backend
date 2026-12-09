"""
User authentication and management views.
"""
import logging
import uuid
from rest_framework import viewsets, status, generics
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView
from rest_framework_simplejwt.tokens import RefreshToken
from django.conf import settings
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.tokens import default_token_generator
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from .models import User, Role
from .serializers import (
    UserSerializer, RegisterSerializer, InviteUserSerializer,
    CreateEmployeeSerializer, ChangePasswordSerializer,
    PasswordResetRequestSerializer, PasswordResetConfirmSerializer,
)

logger = logging.getLogger(__name__)

from apps.tenancy.permissions import (
    IsCompanyAdmin, SameTenantPermission, ErpResourcePermission,
    require_erp_action,
)


class RegisterView(generics.CreateAPIView):
    """Register a new company owner (creates company + admin user)."""
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        refresh = RefreshToken.for_user(user)
        return Response({
            'user': UserSerializer(user).data,
            'access': str(refresh.access_token),
            'refresh': str(refresh),
        }, status=status.HTTP_201_CREATED)


class PasswordResetRequestView(APIView):
    """Request a password-reset email for a standalone account."""
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        from .email_service import (
            build_password_reset_url,
            email_configured,
            send_password_reset_email,
        )
        from .schema_auth import activate_standalone_schema

        activate_standalone_schema(request)

        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email'].strip().lower()
        payload = {
            'detail': (
                'If an account exists for that email, password reset instructions '
                'have been sent. Check your inbox (and spam folder).'
            ),
            'email_sent': False,
        }

        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user and user.has_usable_password():
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            reset_url = build_password_reset_url(
                uid,
                token,
                request=request,
                tenant=getattr(request, 'tenant', None),
            )
            logger.info(
                'Password reset requested for %s (uid=%s, frontend=%s)',
                email,
                uid,
                getattr(settings, 'FRONTEND_URL', ''),
            )

            sent = False
            if email_configured():
                sent = send_password_reset_email(
                    to_email=user.email,
                    reset_url=reset_url,
                    user_name=getattr(user, 'full_name', None) or user.email,
                )
                payload['email_sent'] = sent
                if not sent:
                    payload['detail'] = (
                        'We could not send the reset email right now. '
                        'Please try again in a few minutes or contact support.'
                    )
                    return Response(payload, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            else:
                logger.warning(
                    'SMTP not configured — password reset email not sent for %s',
                    email,
                )
                if not settings.DEBUG:
                    payload['detail'] = (
                        'Password reset email is not configured on this server. '
                        'Please contact your administrator.'
                    )
                    return Response(payload, status=status.HTTP_503_SERVICE_UNAVAILABLE)

            # Local/dev convenience: optionally expose token so UI can continue without mail.
            expose = (
                settings.DEBUG
                and getattr(settings, 'EMAIL_DEV_EXPOSE_RESET_TOKEN', False)
                and (not sent or not email_configured())
            )
            if expose:
                payload['uid'] = uid
                payload['token'] = token
                payload['dev_reset'] = True
                payload['reset_url'] = reset_url
                if not sent:
                    payload['detail'] = (
                        'SMTP is not configured. Use the on-screen reset form '
                        f'or open: {reset_url}'
                    )

        return Response(payload, status=status.HTTP_200_OK)


class PasswordResetConfirmView(APIView):
    """Confirm password reset with uid + token and set a new password."""
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        from .schema_auth import activate_standalone_schema

        activate_standalone_schema(request)

        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        uid = serializer.validated_data['uid']
        token = serializer.validated_data['token']
        new_password = serializer.validated_data['new_password']

        try:
            user_id = force_str(urlsafe_base64_decode(uid))
            user = User.objects.get(pk=user_id, is_active=True)
        except (User.DoesNotExist, ValueError, TypeError, OverflowError):
            return Response(
                {'detail': 'Invalid or expired reset link. Request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not default_token_generator.check_token(user, token):
            return Response(
                {'detail': 'Invalid or expired reset link. Request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.set_password(new_password)
        user.save(update_fields=['password'])
        return Response({'detail': 'Password updated. You can sign in now.'}, status=status.HTTP_200_OK)



@api_view(['GET'])
@permission_classes([IsAuthenticated])
def me(request):
    """Get current user profile with company branding and effective permissions."""
    from apps.tenancy.serializers import CompanySerializer
    from apps.rbac.services import resolve_effective_permissions, resolve_role_context
    from apps.tenancy.module_catalog import CORE_FEATURES

    # Pull latest modules only on cache miss (auth path usually warmed the cache)
    if request.user.company_id and getattr(request.user.company, 'external_tenant_id', None):
        from django.core.cache import cache
        from apps.tenancy.entitlements import modules_cache_key, refresh_company_modules_from_central
        if cache.get(modules_cache_key(request.user.company_id)) is None:
            refresh_company_modules_from_central(request.user.company)

    user_data = UserSerializer(request.user).data
    company_data = None
    if request.user.company:
        # Refresh company from DB after possible modules update
        request.user.company.refresh_from_db()
        company_data = CompanySerializer(request.user.company).data

    permissions = sorted(resolve_effective_permissions(request))
    role_id, role_slug = resolve_role_context(request)
    enabled_modules = list(CORE_FEATURES)
    if request.user.company:
        stored = list(request.user.company.enabled_modules or [])
        enabled_modules = stored if stored else list(CORE_FEATURES)

    from apps.tenancy.branch_scope import branches_payload
    branch_info = branches_payload(request)

    return Response({
        'user': user_data,
        'company': company_data,
        'permissions': permissions,
        # Backward-compatible alias
        'erp_permissions': permissions,
        'enabled_modules': enabled_modules,
        'central_role_id': str(role_id) if role_id else None,
        'role_slug': role_slug or request.user.role,
        **branch_info,
    })


class UserViewSet(viewsets.ModelViewSet):
    serializer_class = UserSerializer
    # List/retrieve stay open for assignee pickers; writes gated below.
    permission_classes = [IsAuthenticated]
    filterset_fields = ['is_active', 'role']
    search_fields = ['full_name', 'email', 'user_code', 'phone']
    ordering_fields = ['created_at', 'full_name', 'email', 'role']
    ordering = ['-created_at']

    def get_queryset(self):
        user = self.request.user
        if not user.is_authenticated or not user.company:
            return User.objects.none()
        # All users in the same company — tenant/schema isolation
        qs = User.objects.filter(company=user.company).select_related(
            'department', 'team', 'designation',
        )
        # When multi-unit mode is on, only users assigned to the active unit
        # (admins see full roster — see users_for_active_branch).
        from apps.users.user_access_sync import (
            refresh_company_user_access_from_central,
            users_for_active_branch,
        )
        try:
            refresh_company_user_access_from_central(user.company)
        except Exception:
            pass
        return users_for_active_branch(qs, self.request).order_by('-created_at', 'full_name')

    def get_permissions(self):
        if self.action in ['create', 'destroy', 'invite', 'create_employee', 'deactivate', 'activate']:
            return [IsAuthenticated(), IsCompanyAdmin()]
        if self.action in ['update', 'partial_update']:
            return [IsAuthenticated()]
        return [IsAuthenticated()]

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        user = request.user
        # Users can update themselves; editing others needs org_users.update
        if str(instance.id) != str(user.id):
            if not require_erp_action(
                request, 'org_users', 'update',
                role_fallback=lambda u: u.role == Role.ADMIN,
            ):
                return Response({'detail': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated, IsCompanyAdmin])
    def invite(self, request):
        """Invite a new user to the company."""
        serializer = InviteUserSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # Check if user already exists
        if User.objects.filter(email=data['email']).exists():
            return Response({'detail': 'User with this email already exists.'}, status=status.HTTP_400_BAD_REQUEST)

        # Create user with a temporary password
        from apps.rbac.models import synthetic_role_id
        temp_password = str(uuid.uuid4())[:12]
        role = data['role']
        user = User.objects.create_user(
            email=data['email'],
            full_name=data['full_name'],
            password=temp_password,
            company=request.user.company,
            role=role,
            central_role_id=synthetic_role_id(request.user.company_id, role),
            role_slug=role,
            role_name=dict(Role.choices).get(role, role),
        )
        if data.get('department'):
            user.department_id = data['department']
        if data.get('team'):
            user.team_id = data['team']
        if data.get('designation'):
            user.designation_id = data['designation']
        user.save()
        from apps.users.user_access_sync import stamp_user_org_access_from_request
        stamp_user_org_access_from_request(user, request)

        return Response({
            'user': UserSerializer(user).data,
            'temp_password': temp_password,  # In production, email this instead
            'message': 'User invited successfully.'
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated, IsCompanyAdmin], url_path='create-employee')
    def create_employee(self, request):
        """Create an employee with an admin-set password."""
        serializer = CreateEmployeeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if User.objects.filter(email__iexact=data['email']).exists():
            return Response(
                {'detail': 'User with this email already exists.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from apps.rbac.models import synthetic_role_id
        role = data['role']
        user = User.objects.create_user(
            email=data['email'].strip().lower(),
            full_name=data['full_name'],
            password=data['password'],
            company=request.user.company,
            role=role,
            central_role_id=synthetic_role_id(request.user.company_id, role),
            role_slug=role,
            role_name=dict(Role.choices).get(role, role),
        )
        from apps.users.user_access_sync import stamp_user_org_access_from_request
        stamp_user_org_access_from_request(user, request)
        return Response({
            'user': UserSerializer(user).data,
            'message': 'Employee created successfully.',
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        """KPI strip for Users page — same company/branch visibility as list."""
        qs = self.filter_queryset(self.get_queryset())
        total = qs.count()
        active = qs.filter(is_active=True).count()
        inactive = qs.filter(is_active=False).count()
        admins_managers = qs.filter(role__in=[Role.ADMIN, Role.MANAGER, Role.CEO]).count()
        return Response({
            'total': total,
            'active': active,
            'inactive': inactive,
            'admins_managers': admins_managers,
        })

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated, IsCompanyAdmin])
    def deactivate(self, request, pk=None):
        user = self.get_object()
        user.is_active = False
        user.save()
        return Response({'message': 'User deactivated.'})

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated, IsCompanyAdmin])
    def activate(self, request, pk=None):
        user = self.get_object()
        user.is_active = True
        user.save()
        return Response({'message': 'User activated.'})

    @action(detail=False, methods=['post'], permission_classes=[IsAuthenticated])
    def change_password(self, request):
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        if not user.check_password(serializer.validated_data['old_password']):
            return Response({'old_password': 'Incorrect password.'}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(serializer.validated_data['new_password'])
        user.save()
        return Response({'message': 'Password changed successfully.'})
