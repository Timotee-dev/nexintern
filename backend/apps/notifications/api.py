from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Notification, NotificationKind, NotificationPreference


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "kind", "title", "body", "data", "read_at", "created_at"]


class NotificationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """The caller's notifications, newest first. ?unread=true for unread only."""

    serializer_class = NotificationSerializer

    def get_queryset(self):
        qs = Notification.objects.filter(user=self.request.user)
        if self.request.query_params.get("unread", "").lower() in ("1", "true", "yes"):
            qs = qs.filter(read_at__isnull=True)
        return qs

    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        return Response({"unread": Notification.objects.filter(user=request.user, read_at__isnull=True).count()})

    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        notification = self.get_object()
        if notification.read_at is None:
            notification.read_at = timezone.now()
            notification.save(update_fields=["read_at", "updated_at"])
        return Response(self.get_serializer(notification).data)

    @action(detail=False, methods=["post"], url_path="read-all")
    def read_all(self, request):
        updated = Notification.objects.filter(user=request.user, read_at__isnull=True).update(read_at=timezone.now())
        return Response({"marked_read": updated})


class PreferenceSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=NotificationKind.choices)
    in_app = serializers.BooleanField(required=False, default=True)
    email = serializers.BooleanField(required=False, default=True)
    push = serializers.BooleanField(required=False, default=True)


class PreferencesView(APIView):
    """GET: every notification kind with the caller's settings. PUT: a list of settings to change."""

    def get(self, request):
        saved = {p.kind: p for p in NotificationPreference.objects.filter(user=request.user)}
        return Response([
            {"kind": kind, "label": label, "in_app": getattr(saved.get(kind), "in_app", True),
             "email": getattr(saved.get(kind), "email", True), "push": getattr(saved.get(kind), "push", True)}
            for kind, label in NotificationKind.choices
        ])

    def put(self, request):
        data = PreferenceSerializer(data=request.data, many=True)
        data.is_valid(raise_exception=True)
        for item in data.validated_data:
            NotificationPreference.objects.update_or_create(
                user=request.user, kind=item["kind"], defaults={k: item[k] for k in ("in_app", "email", "push")}
            )
        return self.get(request)
