from django.conf import settings
from django.db import connection
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.views import exception_handler as drf_exception_handler


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state of the resource."
    default_code = "conflict"


def exception_handler(exc, context):
    """Every error has the same shape: {"error": {"code", "message", "details"}}."""
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    detail = response.data
    if isinstance(detail, dict) and set(detail) == {"detail"}:
        message, details = str(detail["detail"]), None
        code = getattr(detail["detail"], "code", None) or getattr(exc, "default_code", "error")
    else:
        message, details, code = "Validation failed.", detail, "validation_error"
    response.data = {"error": {"code": code, "message": message, "details": details}}
    return response


class HealthView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []

    def get(self, request):
        checks = {"database": "ok", "agent_dispatch": settings.AGENT_DISPATCH}
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            checks["database"] = "error"
        if settings.AGENT_DISPATCH == "celery":
            try:
                import redis

                redis.Redis.from_url(settings.CELERY_BROKER_URL, socket_timeout=2).ping()
                checks["redis"] = "ok"
            except Exception:
                checks["redis"] = "error"
        healthy = "error" not in checks.values()
        return Response({"status": "ok" if healthy else "degraded", "checks": checks}, status=200 if healthy else 503)


def frontend_url(request=None) -> str:
    """Base URL for links in emails and OAuth redirects."""
    if settings.FRONTEND_URL:
        return settings.FRONTEND_URL
    return request.build_absolute_uri("/").rstrip("/") if request is not None else ""
