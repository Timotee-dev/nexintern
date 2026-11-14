from django.conf import settings
from django.core import signing
from django.http import HttpResponseRedirect
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.agents.engine import PermanentError, RetryableError
from apps.audit.models import record as audit
from apps.common.api import frontend_url

from . import gmail
from .models import EmailAccount


class ServiceUnavailable(APIException):
    status_code = 503
    default_detail = "Email connection is not set up on this server yet."
    default_code = "not_configured"


class EmailAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailAccount
        fields = ["id", "provider", "email_address", "status", "scopes", "created_at"]  # never the tokens


class ConnectView(APIView):
    """Returns the Google consent URL. The student approves there; Google sends them back to the callback."""

    def get(self, request):
        try:
            return Response({"authorization_url": gmail.authorization_url(request.user)})
        except gmail.NotConfigured:
            raise ServiceUnavailable() from None


class CallbackView(APIView):
    """Google redirects the browser here. The signed `state` says which user started the flow."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        target = f"{frontend_url(request)}/app/settings"
        try:
            user = User.objects.get(pk=gmail.user_id_from_state(request.query_params.get("state", "")), is_active=True)
        except (signing.BadSignature, User.DoesNotExist, KeyError):
            return HttpResponseRedirect(f"{target}?error=invalid_state")
        if request.query_params.get("error") or not request.query_params.get("code"):
            return HttpResponseRedirect(f"{target}?error=denied")
        try:
            account = gmail.complete_connection(user, request.query_params["code"])
        except (PermanentError, RetryableError):
            return HttpResponseRedirect(f"{target}?error=failed")
        audit("email.connect", actor=user, target=account, request=request, address=account.email_address)
        return HttpResponseRedirect(f"{target}?connected=1")


class EmailAccountViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = EmailAccountSerializer
    pagination_class = None

    def get_queryset(self):
        return EmailAccount.objects.filter(user=self.request.user).exclude(status=EmailAccount.Status.REVOKED)

    @action(detail=True, methods=["post"])
    def disconnect(self, request, pk=None):
        account = self.get_object()
        gmail.disconnect(account)
        audit("email.disconnect", actor=request.user, target=account, request=request)
        return Response({"detail": "Disconnected. Access was revoked and the stored tokens were deleted."})
