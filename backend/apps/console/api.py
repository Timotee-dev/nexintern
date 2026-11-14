"""
Platform operations: numbers, failed work, and the few things only an admin may do.
Every look at another person's task is written to the audit log.
"""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import Role, User
from apps.agents import engine
from apps.agents.models import ACTIVE, RUNNABLE, AgentAction, AgentStep, AgentTask, TaskStatus
from apps.ai_engine import llm
from apps.ai_engine.models import AIUsageRecord
from apps.applications.models import Application, ApplicationSubmission, Offer
from apps.audit.models import AuditLog
from apps.audit.models import record as audit
from apps.common.api import Conflict, frontend_url
from apps.common.mail import send_mail
from apps.common.permissions import IsPlatformAdmin
from apps.companies.models import Company
from apps.employers.models import EmployerProfile
from apps.integrations import gmail
from apps.integrations.models import EmailAccount
from apps.opportunities.models import Opportunity
from apps.universities.models import University, UniversityAdminProfile


class OverviewView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        now = timezone.now()
        day = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        month = day.replace(day=1)
        cost = lambda since: AIUsageRecord.objects.filter(created_at__gte=since).aggregate(t=Sum("cost_usd"))["t"] or Decimal(0)  # noqa: E731
        tasks = dict(AgentTask.objects.values_list("status").annotate(n=Count("id")))
        oldest = AgentTask.objects.filter(status__in=RUNNABLE).order_by("created_at").values_list("created_at", flat=True).first()
        delivered = [ApplicationSubmission.Status.SENT, ApplicationSubmission.Status.CONFIRMED]
        return Response({
            "people": {"students": User.objects.filter(role=Role.STUDENT, is_active=True).count(),
                       "employers": User.objects.filter(role=Role.EMPLOYER, is_active=True).count(),
                       "employers_awaiting_verification": EmployerProfile.objects.filter(company__isnull=False, verified_at__isnull=True).count(),
                       "institutions_unverified": University.objects.filter(is_verified=False).count()},
            "companies": {"total": Company.objects.filter(deleted_at__isnull=True).count(),
                          "by_verification": dict(Company.objects.filter(deleted_at__isnull=True).values_list("verification_status").annotate(n=Count("id")))},
            "opportunities": {"open": Opportunity.objects.filter(status="OPEN").count(),
                              "open_confirmed": Opportunity.objects.filter(status="OPEN", evidence_level__startswith="CONFIRMED").count()},
            "applications": {"by_status": dict(Application.objects.values_list("status").annotate(n=Count("id"))),
                             "prepared": Application.objects.exclude(status__in=["DISCOVERED", "RESEARCHING", "MATCHED"]).count(),
                             "submitted": ApplicationSubmission.objects.filter(status__in=delivered).values("application").distinct().count(),
                             "by_channel": dict(ApplicationSubmission.objects.filter(status__in=delivered).values_list("channel").annotate(n=Count("id"))),
                             "placements": Offer.objects.filter(status=Offer.Status.ACCEPTED).count()},
            "agent_tasks": {"by_status": tasks,
                            "active": sum(tasks.get(s, 0) for s in (*ACTIVE, *RUNNABLE)),
                            "failed": tasks.get(TaskStatus.FAILED, 0),
                            "failed_last_24h": AgentTask.objects.filter(status=TaskStatus.FAILED, finished_at__gte=now - timedelta(days=1)).count(),
                            "retries_total": AgentTask.objects.aggregate(t=Sum("retry_count"))["t"] or 0},
            "queue": {"dispatch": settings.AGENT_DISPATCH,
                      "waiting": sum(tasks.get(s, 0) for s in RUNNABLE),
                      "oldest_waiting_seconds": int((now - oldest).total_seconds()) if oldest else 0,
                      "stuck_with_dead_worker": AgentTask.objects.filter(status__in=ACTIVE, lease_expires_at__lt=now).count(),
                      "last_worker_heartbeat": AgentTask.objects.exclude(heartbeat_at=None).order_by("-heartbeat_at").values_list("heartbeat_at", flat=True).first()},
            "ai": {"configured": llm.configured(), "cost_today_usd": cost(day), "cost_month_usd": cost(month),
                   "daily_limit_usd": settings.LLM_GLOBAL_DAILY_USD,
                   "monthly_limit_usd": settings.LLM_GLOBAL_MONTHLY_USD,
                   "by_model_this_month": list(AIUsageRecord.objects.filter(created_at__gte=month).values("model")
                                               .annotate(calls=Count("id"), input_tokens=Sum("input_tokens"), output_tokens=Sum("output_tokens"), cost_usd=Sum("cost_usd")))},
            "email": {"gmail_configured": gmail.configured(), "connected_mailboxes": EmailAccount.objects.filter(status="CONNECTED").count(),
                      "broken_mailboxes": EmailAccount.objects.filter(status="ERROR").count()},
            "api_errors_logged": "see server logs (structured JSON)",
        })


class AdminTaskSerializer(serializers.ModelSerializer):
    user_email = serializers.CharField(source="user.email")
    steps = serializers.SerializerMethodField()
    errors = serializers.SerializerMethodField()

    class Meta:
        model = AgentTask
        fields = ["id", "workflow", "status", "user_email", "current_step", "last_error", "retry_count", "run_count",
                  "trace_id", "created_at", "finished_at", "steps", "errors"]

    def get_steps(self, task):
        return [{"name": s.name, "status": s.status, "attempts": s.attempt_count} for s in task.steps.all()]

    def get_errors(self, task):
        return [{"type": e.error_type, "message": e.message[:500], "retryable": e.retryable, "at": e.created_at} for e in task.errors.all()[:10]]


class AdminTaskViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """All users' tasks (inputs and outputs are not shown). ?status=FAILED by default-friendly filter."""

    permission_classes = [IsPlatformAdmin]
    serializer_class = AdminTaskSerializer

    def get_queryset(self):
        qs = AgentTask.objects.select_related("user").prefetch_related("steps", "errors")
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"].upper())
        if self.request.query_params.get("workflow"):
            qs = qs.filter(workflow=self.request.query_params["workflow"])
        return qs

    def retrieve(self, request, *args, **kwargs):
        audit("admin.task.view", actor=request.user, target=self.get_object(), request=request)
        return super().retrieve(request, *args, **kwargs)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def retry(self, request, pk=None):
        """
        Re-queue a failed task from its last checkpoint. Refused when an external action was
        left with an unknown outcome: retrying could repeat it, so that needs a human decision.
        """
        task = AgentTask.objects.select_for_update().get(pk=self.get_object().pk)
        if task.status != TaskStatus.FAILED:
            raise Conflict(f"Only failed tasks can be retried; this one is {task.status}.")
        if task.actions.filter(status=AgentAction.Status.STARTED).exists():
            raise Conflict("An external action in this task has an unknown outcome. It is not safe to retry automatically.")
        task.steps.filter(status=AgentStep.Status.FAILED).update(status=AgentStep.Status.PENDING)
        task.status, task.retry_count, task.next_run_at, task.finished_at, task.last_error = TaskStatus.QUEUED, 0, None, None, ""
        task.runtime_seconds = 0
        task.save()
        engine.dispatch(task.pk)
        audit("admin.task.retry", actor=request.user, target=task, request=request)
        return Response(AdminTaskSerializer(task).data)


class InstitutionViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Institutions students added themselves, waiting to be confirmed."""

    permission_classes = [IsPlatformAdmin]

    class Row(serializers.ModelSerializer):
        students = serializers.IntegerField(source="students.count", read_only=True)

        class Meta:
            model = University
            fields = ["id", "name", "short_name", "kind", "state", "is_verified", "students"]

    serializer_class = Row

    def get_queryset(self):
        return University.objects.filter(is_verified=False).order_by("name")

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        university = self.get_object()
        university.is_verified = True
        university.save(update_fields=["is_verified", "updated_at"])
        audit("admin.institution.verify", actor=request.user, target=university, request=request)
        return Response({"detail": "Verified."})


class UniversityAdminSerializer(serializers.Serializer):
    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=200)
    university = serializers.PrimaryKeyRelatedField(queryset=University.objects.all())
    job_title = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")

    def validate_email(self, value):
        if User.objects.filter(email=value.lower()).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value.lower()


class UniversityAdminView(APIView):
    """Create an institution's administrator. They get an email link to set their own password."""

    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        rows = UniversityAdminProfile.objects.select_related("user", "university")
        return Response([{"email": r.user.email, "full_name": r.user.full_name, "university": r.university.name, "job_title": r.job_title,
                          "active": r.user.is_active} for r in rows])

    @transaction.atomic
    def post(self, request):
        data = UniversityAdminSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = data.validated_data
        user = User(email=fields["email"], full_name=fields["full_name"], role=Role.UNIVERSITY_ADMIN, email_verified_at=timezone.now())
        user.set_unusable_password()
        user.save()
        UniversityAdminProfile.objects.create(user=user, university=fields["university"], job_title=fields["job_title"])
        if not fields["university"].is_verified:
            University.objects.filter(pk=fields["university"].pk).update(is_verified=True)
        uid, token = urlsafe_base64_encode(force_bytes(user.pk)), default_token_generator.make_token(user)
        send_mail(user.email, "Your NEXINTERN institution account",
                  f"Hello {user.full_name},\n\nAn administrator account for {fields['university'].name} has been created for you.\n"
                  f"Set your password here (valid for one hour):\n{frontend_url(request)}/reset-password?uid={uid}&token={token}\n")
        audit("admin.university_admin.create", actor=request.user, target=user, request=request, university=str(fields["university"].pk))
        return Response({"email": user.email, "university": fields["university"].name}, status=status.HTTP_201_CREATED)


class AuditLogView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        logs = AuditLog.objects.select_related("actor")
        if request.query_params.get("action"):
            logs = logs.filter(action__startswith=request.query_params["action"])
        return Response([{"at": l.created_at, "actor": l.actor.email if l.actor_id else None, "action": l.action,
                          "target": f"{l.target_type}:{l.target_id}" if l.target_id else "", "ip": l.ip_address} for l in logs[:200]])
