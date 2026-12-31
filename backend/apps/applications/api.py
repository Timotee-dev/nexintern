from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.agents import engine
from apps.agents.models import AgentApproval
from apps.audit.models import record as audit
from apps.common.api import Conflict
from apps.common.permissions import IsStudent
from apps.opportunities import matching
from apps.students.api import profile_of

from . import documents
from .models import Application, ApplicationDocument, ApplicationEvent, ApplicationSubmission
from .models import ApplicationStatus as S
from .services import SUBMISSION_APPROVAL_KIND, InvalidTransition, transition
from .workflows import SUBMIT, active_submission_tasks

STUDENT = ApplicationEvent.ActorType.STUDENT
PIPELINE = [
    ("preparing", [S.DISCOVERED, S.RESEARCHING, S.MATCHED, S.DOCUMENTS_PREPARED]),
    ("needs_you", [S.AWAITING_APPROVAL, S.APPROVED]),
    ("sent", [S.SUBMITTING, S.SUBMITTED, S.UNDER_REVIEW]),
    ("interview", [S.INTERVIEW_INVITED]),
    ("accepted", [S.ACCEPTED]),
    ("closed", [S.REJECTED, S.WITHDRAWN, S.FAILED]),
]


class DocumentSerializer(serializers.ModelSerializer):
    written_by = serializers.SerializerMethodField()

    class Meta:
        model = ApplicationDocument
        fields = ["id", "kind", "version", "content", "sha256", "written_by", "created_at"]

    def get_written_by(self, document):
        return "ai" if document.ai_generation_id else "template_or_student"


class SubmissionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApplicationSubmission
        fields = ["id", "channel", "destination", "status", "provider_reference", "evidence", "error", "completed_at"]


class EventSerializer(serializers.ModelSerializer):
    class Meta:
        model = ApplicationEvent
        fields = ["from_status", "to_status", "actor_type", "note", "created_at"]


class ApplicationSerializer(serializers.ModelSerializer):
    company = serializers.CharField(source="opportunity.company.name", read_only=True)
    opportunity_title = serializers.CharField(source="opportunity.title", read_only=True)
    evidence = serializers.CharField(source="opportunity.get_evidence_level_display", read_only=True)

    class Meta:
        model = Application
        fields = ["id", "company", "opportunity", "opportunity_title", "evidence", "status", "match_score", "next_action", "submitted_at", "created_at"]


class ApplicationDetailSerializer(ApplicationSerializer):
    documents = serializers.SerializerMethodField()
    submissions = SubmissionSerializer(many=True, read_only=True)
    events = EventSerializer(many=True, read_only=True)
    pending_approval = serializers.SerializerMethodField()
    interviews = serializers.SerializerMethodField()
    offer = serializers.SerializerMethodField()

    class Meta(ApplicationSerializer.Meta):
        fields = [*ApplicationSerializer.Meta.fields, "match_explanation", "documents", "submissions", "events",
                  "pending_approval", "interviews", "offer"]

    def get_interviews(self, application):
        return [{"id": str(i.pk), "scheduled_at": i.scheduled_at, "mode": i.mode, "location": i.location, "notes": i.notes, "status": i.status}
                for i in application.interviews.order_by("scheduled_at")]

    def get_offer(self, application):
        offer = getattr(application, "offer", None)
        return {"status": offer.status, "start_date": offer.start_date, "responded_at": offer.responded_at} if offer else None

    def get_documents(self, application):
        newest = {}
        for document in application.documents.order_by("kind", "-version"):
            newest.setdefault(document.kind, document)
        return DocumentSerializer(newest.values(), many=True).data

    def get_pending_approval(self, application):
        approval = application.approvals.filter(status=AgentApproval.Status.PENDING).first()
        return str(approval.pk) if approval else None


class ReviseSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=300, required=False)
    body = serializers.CharField(max_length=10000, required=False)
    cover_letter = serializers.CharField(max_length=10000, required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Send at least one of subject, body or cover_letter.")
        return attrs


class ApplicationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """The student's applications: list (filter with ?status=), detail with history, and the pipeline view."""

    permission_classes = [IsStudent]

    def get_serializer_class(self):
        return ApplicationSerializer if self.action == "list" else ApplicationDetailSerializer

    def get_queryset(self):
        qs = Application.objects.filter(student__user=self.request.user).select_related("opportunity__company")
        if self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"].upper())
        scope = self.request.query_params.get("scope", "")
        if scope == "jobs":
            qs = qs.filter(opportunity__kind="JOB")
        elif scope == "placements":
            qs = qs.exclude(opportunity__kind="JOB")
        return qs

    @action(detail=False, methods=["get"])
    def pipeline(self, request):
        rows = list(self.get_queryset())
        columns = [{"column": name, "statuses": statuses,
                    "applications": ApplicationSerializer([a for a in rows if a.status in statuses], many=True).data}
                   for name, statuses in PIPELINE]
        return Response({"total": len(rows), "columns": columns})

    @action(detail=False, methods=["get"])
    def drafts(self, request):
        """Every email NEXINTERN has written for this student, newest first, with who it goes to and what stage it is at."""
        rows = []
        qs = self.get_queryset().prefetch_related("documents", "approvals", "opportunity__company__contacts").order_by("-created_at")
        for application in qs:
            email = documents.latest(application, ApplicationDocument.Kind.EMAIL_BODY)
            if email is None:
                continue
            subject, body = documents.split_subject(email.content)
            opportunity = application.opportunity
            contact = opportunity.company.contacts.filter(kind="EMAIL", value__iexact=opportunity.application_email).first() if opportunity.application_email else None
            approval = next((a for a in application.approvals.all() if a.status == AgentApproval.Status.PENDING), None)
            script = documents.latest(application, ApplicationDocument.Kind.CALL_SCRIPT)
            rows.append({
                "id": str(application.pk), "company": opportunity.company.name, "title": opportunity.title, "status": application.status,
                "next_action": application.next_action, "to_email": opportunity.application_email, "to_phone": opportunity.application_phone, "apply_url": opportunity.application_url if opportunity.kind == "JOB" else "", "is_job": opportunity.kind == "JOB",
                "email_check": contact.check_status if contact else ("" if not opportunity.application_email else "UNCHECKED"),
                "channel": "PHONE" if (opportunity.application_method == "PHONE" and not opportunity.application_email) else "EMAIL",
                "subject": subject, "body": body, "call_script": script.content if script else "",
                "pending_approval": str(approval.pk) if approval else None, "created_at": application.created_at,
            })
        return Response({"count": len(rows), "results": rows})

    def _move(self, application, status, note=""):
        try:
            return transition(application, status, actor_type=STUDENT, actor=self.request.user, note=note)
        except InvalidTransition as exc:
            raise Conflict(str(exc)) from None

    def _stop_submission(self, application):
        for task in active_submission_tasks(application):
            engine.cancel_task(task)
        application.approvals.filter(status=AgentApproval.Status.PENDING).update(status=AgentApproval.Status.EXPIRED, decided_at=timezone.now())

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def withdraw(self, request, pk=None):
        application = self.get_object()
        self._stop_submission(application)
        self._move(application, S.WITHDRAWN, "Withdrawn by the student")
        audit("application.withdraw", actor=request.user, target=application, request=request)
        return Response(ApplicationDetailSerializer(application).data)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def revise(self, request, pk=None):
        """Edit the message or cover letter. Any pending approval is void: the new version needs a fresh one."""
        application = self.get_object()
        if application.status not in (S.DOCUMENTS_PREPARED, S.AWAITING_APPROVAL, S.FAILED):
            raise Conflict(f"A {application.status} application can no longer be edited.")
        data = ReviseSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        changes = data.validated_data
        if "subject" in changes or "body" in changes:
            current = documents.latest(application, ApplicationDocument.Kind.EMAIL_BODY)
            subject, body = documents.split_subject(current.content) if current else ("", "")
            documents.add_document(application, ApplicationDocument.Kind.EMAIL_BODY,
                                   f"Subject: {changes.get('subject', subject)}\n\n{changes.get('body', body)}")
        if "cover_letter" in changes:
            documents.add_document(application, ApplicationDocument.Kind.COVER_LETTER, changes["cover_letter"])
        self._stop_submission(application)
        if application.status == S.FAILED:
            self._move(application, S.AWAITING_APPROVAL, "Edited after a failed attempt")
        elif application.status == S.AWAITING_APPROVAL:
            self._move(application, S.DOCUMENTS_PREPARED, "Edited by the student")
        task = engine.create_task(request.user, SUBMIT, {"application_id": str(application.pk)})
        audit("application.revise", actor=request.user, target=application, request=request, fields=sorted(changes))
        return Response({**ApplicationDetailSerializer(application).data, "submission_task": str(task.pk)})

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def bounced(self, request, pk=None):
        """The student saw this email bounce in her own Gmail. The address is marked bad for everyone, so it is never used again."""
        from apps.companies.models import CompanyContact
        application = self.get_object()
        submission = application.submissions.order_by("-created_at").first()
        if submission is None or submission.channel != "EMAIL":
            raise Conflict("Only an email that was sent can be reported as bounced.")
        contact = CompanyContact.objects.filter(company=application.opportunity.company, kind="EMAIL", value=submission.destination.lower()).first()
        if contact:
            contact.check_status, contact.check_detail, contact.checked_at = "INVALID", "reported as bounced", timezone.now()
            contact.save(update_fields=["check_status", "check_detail", "checked_at", "updated_at"])
        application.next_action = "This address bounced. Try the company's phone or WhatsApp, or look for another address on its website."
        application.save(update_fields=["next_action", "updated_at"])
        audit("application.bounced", actor=request.user, target=application, request=request, destination=submission.destination)
        return Response(ApplicationDetailSerializer(application).data)

    @action(detail=True, methods=["post"], url_path="confirm-manual-submission")
    @transaction.atomic
    def confirm_manual_submission(self, request, pk=None):
        """
        For applications the student sends themselves (no connected mailbox, or a channel the
        platform cannot use). The record says plainly that this is the student's own statement.
        """
        application = self.get_object()
        approval = application.approvals.filter(kind=SUBMISSION_APPROVAL_KIND, status=AgentApproval.Status.APPROVED).order_by("-decided_at").first()
        if application.status != S.APPROVED or approval is None:
            raise Conflict("Approve the application first, send it, then confirm here.")
        ApplicationSubmission.objects.create(
            application=application, approval=approval, channel=ApplicationSubmission.Channel.MANUAL,
            destination=approval.payload.get("destination", ""), idempotency_key=f"manual:{application.pk}:{approval.pk}",
            status=ApplicationSubmission.Status.SENT, completed_at=timezone.now(),
            evidence={"basis": "student_statement", "note": "The student reported sending this themselves; NEXINTERN did not send it.",
                      "confirmed_at": timezone.now().isoformat()},
        )
        self._move(application, S.SUBMITTING)
        self._move(application, S.SUBMITTED, "The student confirmed sending it themselves")
        application.next_action = "Wait for a reply."
        application.save(update_fields=["next_action", "updated_at"])
        audit("application.manual_submission", actor=request.user, target=application, request=request)
        return Response(ApplicationDetailSerializer(application).data)

    def _respond_to_offer(self, request, accept):
        application = self.get_object()
        offer = getattr(application, "offer", None)
        if offer is None or offer.status != offer.Status.EXTENDED:
            raise Conflict("There is no open offer to respond to.")
        offer.status, offer.responded_at = (offer.Status.ACCEPTED if accept else offer.Status.DECLINED), timezone.now()
        offer.save(update_fields=["status", "responded_at", "updated_at"])
        if accept:
            application.next_action = "Upload your acceptance letter when you receive it."
            application.save(update_fields=["next_action", "updated_at"])
        else:
            self._move(application, S.WITHDRAWN, "The student declined the offer")
        from apps.notifications.models import NotificationKind, notify
        for employer in application.opportunity.company.employer_profiles.select_related("user"):
            notify(employer.user, NotificationKind.EMPLOYER_RESPONSE,
                   f"{request.user.full_name} {'accepted' if accept else 'declined'} your offer", data={"application_id": str(application.pk)})
        audit("application.offer_response", actor=request.user, target=application, request=request, accepted=accept)
        return Response(ApplicationDetailSerializer(application).data)

    @action(detail=True, methods=["post"], url_path="offer/accept")
    @transaction.atomic
    def accept_offer(self, request, pk=None):
        return self._respond_to_offer(request, True)

    @action(detail=True, methods=["post"], url_path="offer/decline")
    @transaction.atomic
    def decline_offer(self, request, pk=None):
        return self._respond_to_offer(request, False)

    @action(detail=True, methods=["get"], url_path=r"documents/(?P<document_id>[0-9a-f-]{36})/pdf")
    def document_pdf(self, request, pk=None, document_id=None):
        document = self.get_object().documents.filter(pk=document_id).first()
        if document is None:
            raise serializers.ValidationError({"document": "Not found."})
        _, text = documents.split_subject(document.content)
        response = HttpResponse(documents.text_pdf(text, document.get_kind_display()), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{document.kind.lower()}-v{document.version}.pdf"'
        return response


class MatchesView(APIView):
    """Ranked opportunities for the student, each with its score breakdown. ?all=true also lists ineligible ones and why."""

    permission_classes = [IsStudent]

    def get(self, request):
        profile = profile_of(request)
        include = request.query_params.get("all", "").lower() in ("1", "true", "yes")
        try:
            limit = max(1, min(int(request.query_params.get("limit", 20)), 100))
        except ValueError:
            limit = 20
        results = []
        scope = request.query_params.get("scope", "")
        ranked = [m for m in matching.rank(profile, include_ineligible=include)
                  if scope not in ("jobs", "placements") or (m.opportunity.kind == "JOB") == (scope == "jobs")]
        for match in ranked[:limit]:
            o = match.opportunity
            results.append({"opportunity": str(o.pk), "title": o.title, "company": o.company.name, "kind": o.kind,
                            "evidence": o.get_evidence_level_display(), **match.explanation()})
        return Response({"count": len(results), "results": results})


class GeneratedCvView(APIView):
    """A CV built from the student's confirmed profile, as a PDF."""

    permission_classes = [IsStudent]

    def get(self, request):
        facts = documents.build_facts(profile_of(request))
        response = HttpResponse(documents.cv_pdf(facts), content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="cv.pdf"'
        return response
