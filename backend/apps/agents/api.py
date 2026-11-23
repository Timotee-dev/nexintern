from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.audit.models import record as audit
from apps.common.api import Conflict

from . import engine
from .models import AgentApproval, AgentStep, AgentTask


class StepSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentStep
        fields = ["name", "sequence", "status", "attempt_count", "output", "started_at", "finished_at"]


class ApprovalSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentApproval
        fields = ["id", "task", "application", "kind", "payload", "status", "decision_note", "expires_at", "decided_at", "created_at"]


class TaskSerializer(serializers.ModelSerializer):
    steps = StepSerializer(many=True, read_only=True)
    pending_approvals = serializers.SerializerMethodField()
    cancel_requested = serializers.BooleanField(read_only=True)

    class Meta:
        model = AgentTask
        fields = [
            "id", "workflow", "status", "current_step", "input", "result", "last_error", "retry_count",
            "next_run_at", "cancel_requested", "pause_requested", "trace_id",
            "created_at", "started_at", "finished_at", "steps", "pending_approvals",
        ]

    def get_pending_approvals(self, task):
        pending = [a for a in task.approvals.all() if a.status == AgentApproval.Status.PENDING]
        return ApprovalSerializer(pending, many=True).data


class TaskCreateSerializer(serializers.Serializer):
    workflow = serializers.CharField(max_length=80)
    input = serializers.DictField(required=False, default=dict)


def _control(fn, *args):
    try:
        return fn(*args)
    except engine.ControlError as exc:
        raise Conflict(str(exc)) from None


class TaskViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """
    Agent tasks. Starting one returns 202 with the task id straight away; the work happens on
    backend workers and carries on whether or not the client stays connected. Poll the task to
    see real progress.
    """

    serializer_class = TaskSerializer

    def get_queryset(self):
        # Strictly the caller's own tasks, for every role. Admin inspection gets its own audited endpoints.
        return AgentTask.objects.filter(user=self.request.user).prefetch_related("steps", "approvals")

    def get_throttles(self):
        self.throttle_scope = "agent_start" if self.action == "create" else None
        return super().get_throttles()

    def create(self, request):
        data = TaskCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            workflow = engine.get_workflow(data.validated_data["workflow"])
        except engine.UnknownWorkflow:
            raise ValidationError({"workflow": "Unknown workflow."}) from None
        if not workflow.user_startable and not request.user.is_platform_admin:
            raise PermissionDenied("You cannot start this workflow.")
        task = engine.create_task(request.user, workflow.name, data.validated_data["input"])
        audit("agent.task.start", actor=request.user, target=task, request=request, workflow=workflow.name)
        return Response(TaskSerializer(task).data, status=status.HTTP_202_ACCEPTED)

    def _act(self, request, fn, name):
        task = _control(fn, self.get_object())
        audit(f"agent.task.{name}", actor=request.user, target=task, request=request)
        return Response(TaskSerializer(self.get_queryset().get(pk=task.pk)).data)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        return self._act(request, engine.pause_task, "pause")

    @action(detail=True, methods=["post"])
    def resume(self, request, pk=None):
        return self._act(request, engine.resume_task, "resume")

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        return self._act(request, engine.cancel_task, "cancel")


class DecisionSerializer(serializers.Serializer):
    note = serializers.CharField(required=False, allow_blank=True, default="")


class ApprovalViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    serializer_class = ApprovalSerializer

    def get_queryset(self):
        qs = AgentApproval.objects.filter(user=self.request.user)
        wanted = self.request.query_params.get("status")
        return qs.filter(status=wanted.upper()) if wanted else qs

    def _decide(self, request, approve):
        data = DecisionSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        approval = _control(engine.decide_approval, self.get_object(), request.user, approve, data.validated_data["note"])
        audit("agent.approval.approve" if approve else "agent.approval.reject", actor=request.user, target=approval,
              request=request, payload_hash=approval.payload_hash)
        return Response(ApprovalSerializer(approval).data)

    @action(detail=False, methods=["get"], url_path="batch-summary")
    def batch_summary(self, request):
        """What approve-all would do right now: how many are waiting, how many fit under today's send limit."""
        return Response(self._batch(request.user))

    @action(detail=False, methods=["post"], url_path="approve-all")
    def approve_all(self, request):
        """
        Approve every waiting application, up to today's send limit. Each approval is still bound to the exact
        message and attachments the student was shown; whatever does not fit today stays waiting.
        """
        info = self._batch(request.user)
        approved = 0
        for approval in AgentApproval.objects.filter(user=request.user, kind="application_submission", status=AgentApproval.Status.PENDING).order_by("created_at")[: info["can_approve_now"]]:
            try:
                engine.decide_approval(approval, request.user, True, "Approved in a batch")
            except engine.ControlError:
                continue
            audit("agent.approval.approve", actor=request.user, target=approval, request=request, payload_hash=approval.payload_hash)
            approved += 1
        return Response({**self._batch(request.user), "approved_now": approved})

    @staticmethod
    def _batch(user):
        waiting = AgentApproval.objects.filter(user=user, kind="application_submission", status=AgentApproval.Status.PENDING).count()
        sent_today = AgentApproval.objects.filter(user=user, kind="application_submission", status=AgentApproval.Status.APPROVED,
                                                  decided_at__gte=timezone.now() - timedelta(hours=24)).count()
        room = max(0, settings.EMAIL_DAILY_SEND_LIMIT - sent_today)
        return {"waiting": waiting, "daily_limit": settings.EMAIL_DAILY_SEND_LIMIT, "approved_last_24h": sent_today,
                "can_approve_now": min(waiting, room)}

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return self._decide(request, True)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        return self._decide(request, False)
