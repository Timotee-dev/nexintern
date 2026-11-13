from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework import generics, serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.audit.models import record as audit
from apps.common.mail import send_mail
from apps.employers.models import EmployerProfile
from apps.students.models import StudentPreference, StudentProfile

from .models import SELF_REGISTER_ROLES, Role, User


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "email", "full_name", "phone", "role", "email_verified_at", "created_at"]
        read_only_fields = ["id", "email", "role", "email_verified_at", "created_at"]


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    full_name = serializers.CharField(max_length=200)
    phone = serializers.CharField(max_length=32, required=False, allow_blank=True)
    role = serializers.ChoiceField(choices=sorted(SELF_REGISTER_ROLES), default=Role.STUDENT)

    def validate_email(self, value):
        value = value.lower()
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate(self, attrs):
        try:
            validate_password(attrs["password"], User(email=attrs["email"], full_name=attrs["full_name"]))
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)}) from None
        return attrs

    @transaction.atomic
    def create(self, data):
        user = User.objects.create_user(**data)
        if user.role == Role.STUDENT:
            profile = StudentProfile.objects.create(user=user)
            StudentPreference.objects.create(student=profile)
        elif user.role == Role.EMPLOYER:
            EmployerProfile.objects.create(user=user)
        return user


class RegisterView(generics.CreateAPIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    serializer_class = RegisterSerializer
    throttle_scope = "auth"

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        send_verification_email(user)
        audit("auth.register", actor=user, target=user, request=request, role=user.role)
        refresh = RefreshToken.for_user(user)
        return Response(
            {"user": UserSerializer(user).data, "access": str(refresh.access_token), "refresh": str(refresh)},
            status=status.HTTP_201_CREATED,
        )


class LoginSerializer(TokenObtainPairSerializer):
    def validate(self, attrs):
        attrs[self.username_field] = attrs[self.username_field].lower()  # emails are stored lower-case
        return super().validate(attrs)


class LoginView(TokenObtainPairView):
    throttle_scope = "auth"
    serializer_class = LoginSerializer


class RefreshView(TokenRefreshView):
    throttle_scope = "auth"


class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer

    def get_object(self):
        return self.request.user


# --- email verification -------------------------------------------------------
VERIFY_SALT = "nexintern.email-verify"


def send_verification_email(user):
    token = signing.dumps({"uid": str(user.pk), "email": user.email}, salt=VERIFY_SALT)
    return send_mail(
        user.email, "Confirm your NEXINTERN email",
        f"Hello {user.full_name},\n\nConfirm your email address by opening this link:\n"
        f"{settings.FRONTEND_URL}/verify-email?token={token}\n\nThe link expires in 3 days. "
        "If you did not create a NEXINTERN account, ignore this message.",
    )


class VerifyEmailRequestView(APIView):
    throttle_scope = "auth"

    def post(self, request):
        if request.user.email_verified_at:
            return Response({"detail": "Email already verified."})
        send_verification_email(request.user)
        return Response({"detail": "Verification email sent."})


class TokenSerializer(serializers.Serializer):
    token = serializers.CharField()


class VerifyEmailConfirmView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    def post(self, request):
        data = TokenSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            claims = signing.loads(data.validated_data["token"], salt=VERIFY_SALT, max_age=settings.EMAIL_VERIFY_MAX_AGE_SECONDS)
            user = User.objects.get(pk=claims["uid"], email=claims["email"], is_active=True)
        except (signing.BadSignature, User.DoesNotExist, KeyError, DjangoValidationError):
            raise serializers.ValidationError({"token": "This link is invalid or has expired."}) from None
        if not user.email_verified_at:
            user.email_verified_at = timezone.now()
            user.save(update_fields=["email_verified_at", "updated_at"])
            audit("auth.email_verified", actor=user, target=user, request=request)
        return Response({"detail": "Email verified."})


# --- password reset -----------------------------------------------------------
class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    def post(self, request):
        data = PasswordResetRequestSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = User.objects.filter(email=data.validated_data["email"].lower(), is_active=True).first()
        if user:
            uid, token = urlsafe_base64_encode(force_bytes(user.pk)), default_token_generator.make_token(user)
            send_mail(
                user.email, "Reset your NEXINTERN password",
                f"Hello {user.full_name},\n\nReset your password here (valid for one hour):\n"
                f"{settings.FRONTEND_URL}/reset-password?uid={uid}&token={token}\n\n"
                "If you did not ask for this, ignore this message; your password is unchanged.",
            )
            audit("auth.password_reset_requested", actor=user, target=user, request=request)
        # Same answer whether or not the account exists, so this cannot be used to find accounts.
        return Response({"detail": "If that email has an account, a reset link has been sent."})


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "auth"

    def post(self, request):
        data = PasswordResetConfirmSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        invalid = serializers.ValidationError({"token": "This link is invalid or has expired."})
        try:
            user = User.objects.get(pk=force_str(urlsafe_base64_decode(data.validated_data["uid"])), is_active=True)
        except (User.DoesNotExist, ValueError, DjangoValidationError):
            raise invalid from None
        if not default_token_generator.check_token(user, data.validated_data["token"]):
            raise invalid
        try:
            validate_password(data.validated_data["new_password"], user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)}) from None
        user.set_password(data.validated_data["new_password"])  # also invalidates this and any other reset link
        user.save(update_fields=["password", "updated_at"])
        audit("auth.password_reset", actor=user, target=user, request=request)
        return Response({"detail": "Password changed. You can now sign in."})
