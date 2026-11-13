"""
Employer portal.

Trust rules:
  * An employer account controls one organization. Until that link is verified (work email on
    the company's own domain, or a platform admin's review) the employer can prepare draft
    opportunities but cannot publish them and cannot see applicants.
  * An employer sees only applications delivered to their own company through NEXINTERN, and
    of each student only what that student approved for sharing in that application.
"""
from django.db import transaction
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.applications import documents
from apps.applications.models import Application, ApplicationEvent, ApplicationSubmission, Interview, Offer
from apps.applications.models import ApplicationStatus as S
from apps.applications.services import InvalidTransition, transition
from apps.audit.models import record as audit
from apps.common.api import Conflict
from apps.common.permissions import IsEmployer, IsPlatformAdmin
from apps.companies import services as company_services
from apps.companies.models import Company, CompanyVerification, VerificationStatus
from apps.notifications.models import NotificationKind, notify
from apps.opportunities.models import Opportunity, OpportunityLocation, OpportunitySkill
from apps.students.services import get_or_create_skill

from .models import EmployerProfile

EMPLOYER = ApplicationEvent.ActorType.EMPLOYER
VISIBLE = [S.SUBMITTED, S.UNDER_REVIEW, S.INTERVIEW_INVITED, S.ACCEPTED, S.REJECTED]


def employer_of(request) -> EmployerProfile:
    profile, _ = EmployerProfile.objects.select_related("company").get_or_create(user=request.user)
    return profile


def verified_employer(request) -> EmployerProfile:
    profile = employer_of(request)
    if profile.company_id is None:
        raise PermissionDenied("Register your organization first.")
    if profile.verified_at is None:
        raise PermissionDenied("Your organization is awaiting verification.")
    return profile


def mark_verified(profile, method, *, verified_by=None, evidence=""):
    profile.verified_at = timezone.now()
    profile.save(update_fields=["verified_at", "updated_at"])
    company = profile.company
    company.verification_status = VerificationStatus.EMPLOYER_VERIFIED
    company.save(update_fields=["verification_status", "updated_at"])
    CompanyVerification.objects.create(company=company, status=VerificationStatus.EMPLOYER_VERIFIED, method=method,
                                       evidence=evidence, verified_by=verified_by)


# --- organization -------------------------------------------------------------
class OrganizationSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    website = serializers.URLField(required=False, allow_blank=True, default="")
    industry = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    description = serializers.CharField(required=False, allow_blank=True, default="")
    headquarters = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    state = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    job_title = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")


def organization_payload(profile):
    company = profile.company
    return {
        "registered": company is not None,
        "verified": profile.verified_at is not None,
        "job_title": profile.job_title,
        "company": company and {
            "id": str(company.pk), "name": company.name, "website": company.website, "industry": company.industry,
            "description": company.description, "headquarters": company.headquarters,
            "verification_status": company.verification_status,
            "locations": [{"state": l.state, "city": l.city} for l in company.locations.all()],
        },
    }


class OrganizationView(APIView):
    permission_classes = [IsEmployer]

    def get(self, request):
        return Response(organization_payload(employer_of(request)))

    @transaction.atomic
    def post(self, request):
        profile = employer_of(request)
        if profile.company_id:
            raise Conflict("Your account is already linked to an organization.")
        data = OrganizationSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = dict(data.validated_data)
        state, city, job_title = fields.pop("state"), fields.pop("city"), fields.pop("job_title")
        company, created = company_services.resolve_company(fields.pop("name"), fields.pop("website"), **fields)
        if company.employer_profiles.exists():
            raise Conflict("This organization is already managed by another account. Contact NEXINTERN support to be added.")
        if created:
            company.origin = Company.Origin.EMPLOYER_REGISTERED
            company.save(update_fields=["origin", "updated_at"])
        if state:
            company_services.add_location(company, state, city)
        profile.company, profile.job_title, profile.is_company_admin = company, job_title, True
        profile.save()
        # A verified work address on the company's own domain is proof enough; anything else waits for an admin.
        user = request.user
        if user.email_verified_at and company.domain and company_services.domain_of(user.email) == company.domain:
            mark_verified(profile, "work_email_domain", evidence=f"Verified email on {company.domain}")
        audit("employer.register_organization", actor=user, target=company, request=request, created=created, verified=bool(profile.verified_at))
        return Response(organization_payload(profile), status=status.HTTP_201_CREATED)


class PendingEmployerViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Platform admins: employers waiting for verification, and the action that verifies one."""

    permission_classes = [IsPlatformAdmin]

    class Row(serializers.ModelSerializer):
        email = serializers.CharField(source="user.email")
        full_name = serializers.CharField(source="user.full_name")
        company = serializers.CharField(source="company.name")
        company_website = serializers.CharField(source="company.website")

        class Meta:
            model = EmployerProfile
            fields = ["id", "email", "full_name", "job_title", "company", "company_website", "created_at"]

    serializer_class = Row

    def get_queryset(self):
        return EmployerProfile.objects.filter(company__isnull=False, verified_at__isnull=True).select_related("user", "company")

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def verify(self, request, pk=None):
        profile = self.get_object()
        mark_verified(profile, "admin_review", verified_by=request.user, evidence=str(request.data.get("note", ""))[:1000])
        notify(profile.user, NotificationKind.ACTION_NEEDED, "Your organization is verified", "You can now publish opportunities and receive applicants.")
        audit("employer.verify", actor=request.user, target=profile, request=request, company=str(profile.company_id))
        return Response({"detail": "Verified."})


# --- opportunities ------------------------------------------------------------
class LocationField(serializers.Serializer):
    state = serializers.CharField(max_length=64)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class SkillField(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    required = serializers.BooleanField(required=False, default=False)


class EmployerOpportunitySerializer(serializers.ModelSerializer):
    kind = serializers.ChoiceField(choices=[Opportunity.Kind.SIWES, Opportunity.Kind.INTERNSHIP, Opportunity.Kind.GRADUATE_INTERNSHIP])
    eligible_courses = serializers.ListField(child=serializers.CharField(max_length=120), max_length=30, required=False)
    locations = LocationField(many=True, required=False, write_only=True)  # written here, rendered in to_representation
    skills = SkillField(many=True, required=False, write_only=True)
    applicants = serializers.SerializerMethodField()

    class Meta:
        model = Opportunity
        fields = ["id", "title", "kind", "status", "description", "requirements", "eligible_courses", "duration_months_min",
                  "duration_months_max", "start_date", "deadline", "work_mode", "locations", "skills", "applicants", "created_at"]
        read_only_fields = ["id", "status", "created_at"]

    def get_applicants(self, opportunity):
        return opportunity.applications.filter(status__in=VISIBLE).count()

    def to_representation(self, opportunity):
        data = super().to_representation(opportunity)
        data["locations"] = [{"state": l.state, "city": l.city} for l in opportunity.locations.all()]
        data["skills"] = [{"name": s.skill.name, "required": s.required} for s in opportunity.skills.select_related("skill").order_by("skill__name")]
        return data

    def validate(self, attrs):
        low = attrs.get("duration_months_min", getattr(self.instance, "duration_months_min", None))
        high = attrs.get("duration_months_max", getattr(self.instance, "duration_months_max", None))
        if low and high and low > high:
            raise serializers.ValidationError({"duration_months_max": "Maximum duration is below the minimum."})
        deadline = attrs.get("deadline")
        if deadline and deadline < timezone.localdate():
            raise serializers.ValidationError({"deadline": "The deadline is in the past."})
        return attrs

    def _relations(self, opportunity, locations, skills):
        if locations is not None:
            opportunity.locations.all().delete()
            for location in locations:
                OpportunityLocation.objects.get_or_create(opportunity=opportunity, state=location["state"].strip(), city=location.get("city", "").strip())
        if skills is not None:
            opportunity.skills.all().delete()
            for skill in skills:
                OpportunitySkill.objects.get_or_create(opportunity=opportunity, skill=get_or_create_skill(skill["name"]),
                                                       defaults={"required": skill.get("required", False)})

    @transaction.atomic
    def create(self, data):
        locations, skills = data.pop("locations", None), data.pop("skills", None)
        confirmed = Opportunity.Evidence.CONFIRMED_SIWES if data["kind"] == Opportunity.Kind.SIWES else Opportunity.Evidence.CONFIRMED_INTERNSHIP
        opportunity = Opportunity.objects.create(
            **data, status=Opportunity.Status.DRAFT, evidence_level=confirmed, application_method=Opportunity.Method.PLATFORM,
            last_checked_at=timezone.now(),
        )
        self._relations(opportunity, locations, skills)
        return opportunity

    @transaction.atomic
    def update(self, opportunity, data):
        locations, skills = data.pop("locations", None), data.pop("skills", None)
        if "kind" in data:
            data["evidence_level"] = (Opportunity.Evidence.CONFIRMED_SIWES if data["kind"] == Opportunity.Kind.SIWES
                                      else Opportunity.Evidence.CONFIRMED_INTERNSHIP)
        opportunity = super().update(opportunity, data)
        self._relations(opportunity, locations, skills)
        return opportunity


class EmployerOpportunityViewSet(viewsets.ModelViewSet):
    """The employer's own postings. New ones start as drafts; publishing needs a verified organization."""

    permission_classes = [IsEmployer]
    serializer_class = EmployerOpportunitySerializer

    def get_queryset(self):
        profile = employer_of(self.request)
        if profile.company_id is None:
            return Opportunity.objects.none()
        return Opportunity.objects.filter(company=profile.company, posted_by__isnull=False).prefetch_related("locations", "skills__skill")

    def perform_create(self, serializer):
        profile = employer_of(self.request)
        if profile.company_id is None:
            raise PermissionDenied("Register your organization first.")
        serializer.save(company=profile.company, posted_by=self.request.user)

    def perform_destroy(self, opportunity):
        if opportunity.status != Opportunity.Status.DRAFT:
            raise Conflict("Only drafts can be deleted. Close a published opportunity instead.")
        opportunity.delete()

    def _set_status(self, request, new_status):
        opportunity = self.get_object()
        if new_status == Opportunity.Status.OPEN:
            verified_employer(request)
            if opportunity.deadline and opportunity.deadline < timezone.localdate():
                raise Conflict("The deadline has passed; update it before publishing.")
        opportunity.status, opportunity.last_checked_at = new_status, timezone.now()
        opportunity.save(update_fields=["status", "last_checked_at", "updated_at"])
        audit(f"opportunity.{new_status.lower()}", actor=request.user, target=opportunity, request=request)
        return Response(self.get_serializer(opportunity).data)

    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        return self._set_status(request, Opportunity.Status.OPEN)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        return self._set_status(request, Opportunity.Status.CLOSED)


# --- applicants ---------------------------------------------------------------
def shared_payload(application) -> dict:
    """What the student approved for this employer to see: the frozen approval behind the delivery."""
    submission = application.submissions.filter(channel=ApplicationSubmission.Channel.PLATFORM).select_related("approval").order_by("-created_at").first()
    return submission.approval.payload if submission else {}


class ApplicantSerializer(serializers.ModelSerializer):
    opportunity_title = serializers.CharField(source="opportunity.title")
    applicant = serializers.SerializerMethodField()

    class Meta:
        model = Application
        fields = ["id", "opportunity", "opportunity_title", "status", "submitted_at", "applicant"]

    def get_applicant(self, application):
        profile = application.student
        return {"full_name": profile.user.full_name, "institution": profile.university.name if profile.university_id else "",
                "course": profile.course_of_study, "level": profile.academic_level}


class ApplicantDetailSerializer(ApplicantSerializer):
    message = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField()
    interviews = serializers.SerializerMethodField()
    offer = serializers.SerializerMethodField()

    class Meta(ApplicantSerializer.Meta):
        fields = [*ApplicantSerializer.Meta.fields, "message", "files", "interviews", "offer"]

    def get_applicant(self, application):
        profile, user = application.student, application.student.user
        return {**super().get_applicant(application), "email": user.email, "phone": user.phone,
                "skills": sorted(r.skill.name for r in profile.skills.filter(confirmed=True).select_related("skill"))}

    def get_message(self, application):
        payload = shared_payload(application)
        return {"subject": payload.get("subject", ""), "body": payload.get("body", ""),
                "cover_letter": (payload.get("cover_letter") or {}).get("text", "")}

    def get_files(self, application):
        return [{"document_id": a["document_id"], "kind": a["kind"], "name": a["name"]} for a in shared_payload(application).get("attachments", [])]

    def get_interviews(self, application):
        return [{"id": str(i.pk), "scheduled_at": i.scheduled_at, "mode": i.mode, "location": i.location, "notes": i.notes, "status": i.status}
                for i in application.interviews.order_by("scheduled_at")]

    def get_offer(self, application):
        offer = getattr(application, "offer", None)
        return {"status": offer.status, "start_date": offer.start_date, "responded_at": offer.responded_at} if offer else None


class InterviewSerializer(serializers.Serializer):
    scheduled_at = serializers.DateTimeField()
    mode = serializers.ChoiceField(choices=["physical", "phone", "video"], default="physical")
    location = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")

    def validate_scheduled_at(self, value):
        if value <= timezone.now():
            raise serializers.ValidationError("The interview time must be in the future.")
        return value


class OfferSerializer(serializers.Serializer):
    start_date = serializers.DateField(required=False, allow_null=True, default=None)
    note = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class NoteSerializer(serializers.Serializer):
    note = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class ApplicantViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Applications delivered to the employer's company through NEXINTERN. Filters: ?status=, ?opportunity=."""

    permission_classes = [IsEmployer]

    def get_serializer_class(self):
        return ApplicantSerializer if self.action == "list" else ApplicantDetailSerializer

    def get_queryset(self):
        profile = verified_employer(self.request)
        qs = (Application.objects.filter(opportunity__company=profile.company, status__in=VISIBLE,
                                         submissions__channel=ApplicationSubmission.Channel.PLATFORM)
              .select_related("opportunity", "student__user", "student__university").distinct().order_by("-submitted_at"))
        params = self.request.query_params
        if params.get("status"):
            qs = qs.filter(status=params["status"].upper())
        if params.get("opportunity"):
            qs = qs.filter(opportunity_id=params["opportunity"])
        return qs

    def _move(self, application, new_status, note=""):
        try:
            transition(application, new_status, actor_type=EMPLOYER, actor=self.request.user, note=note)
        except InvalidTransition as exc:
            raise Conflict(str(exc)) from None

    def _done(self, request, application, name, kind, title, body=""):
        notify(application.student.user, kind, title, body, data={"application_id": str(application.pk)})
        audit(f"applicant.{name}", actor=request.user, target=application, request=request)
        return Response(ApplicantDetailSerializer(application).data)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def review(self, request, pk=None):
        application = self.get_object()
        self._move(application, S.UNDER_REVIEW, "Shortlisted for review")
        application.next_action = "The employer is reviewing your application."
        application.save(update_fields=["next_action", "updated_at"])
        return self._done(request, application, "review", NotificationKind.EMPLOYER_RESPONSE,
                          f"{application.opportunity.company.name} is reviewing your application")

    @action(detail=True, methods=["post"], url_path="invite-to-interview")
    @transaction.atomic
    def invite_to_interview(self, request, pk=None):
        application = self.get_object()
        data = InterviewSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        if application.status != S.INTERVIEW_INVITED:
            self._move(application, S.INTERVIEW_INVITED)
        Interview.objects.create(application=application, status=Interview.Status.CONFIRMED, **data.validated_data)
        when = timezone.localtime(data.validated_data["scheduled_at"]).strftime("%A %d %B %Y, %I:%M %p")
        application.next_action = f"Interview on {when}."
        application.save(update_fields=["next_action", "updated_at"])
        return self._done(request, application, "interview", NotificationKind.INTERVIEW_INVITATION,
                          f"Interview invitation from {application.opportunity.company.name}", f"{when}. {data.validated_data['location']}".strip())

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def offer(self, request, pk=None):
        application = self.get_object()
        data = OfferSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        if hasattr(application, "offer"):
            raise Conflict("An offer has already been made on this application.")
        self._move(application, S.ACCEPTED, data.validated_data["note"])
        Offer.objects.create(application=application, start_date=data.validated_data["start_date"])
        application.next_action = "You have an offer. Accept or decline it."
        application.save(update_fields=["next_action", "updated_at"])
        return self._done(request, application, "offer", NotificationKind.OFFER,
                          f"{application.opportunity.company.name} has offered you a placement", data.validated_data["note"])

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def reject(self, request, pk=None):
        application = self.get_object()
        data = NoteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        self._move(application, S.REJECTED, data.validated_data["note"])
        application.next_action = ""
        application.save(update_fields=["next_action", "updated_at"])
        return self._done(request, application, "reject", NotificationKind.REJECTION,
                          f"{application.opportunity.company.name} did not select your application", data.validated_data["note"])

    @action(detail=True, methods=["get"], url_path="cover-letter")
    def cover_letter(self, request, pk=None):
        text = (shared_payload(self.get_object()).get("cover_letter") or {}).get("text")
        if not text:
            raise Conflict("No cover letter was sent with this application.")
        audit("applicant.download", actor=request.user, target=self.get_object(), request=request, file="cover_letter")
        response = HttpResponse(documents.text_pdf(text, "Cover letter"), content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="cover-letter.pdf"'
        return response

    @action(detail=True, methods=["get"], url_path=r"files/(?P<document_id>[0-9a-f-]{36})")
    def file(self, request, pk=None, document_id=None):
        """A student file, only if it is one the student approved sending with this application and it is unchanged."""
        application = self.get_object()
        approved = {a["document_id"]: a for a in shared_payload(application).get("attachments", [])}
        document = application.student.documents.filter(pk=document_id, deleted_at__isnull=True).first() if document_id in approved else None
        if document is None or document.sha256 != approved[document_id]["sha256"]:
            return Response({"error": {"code": "not_found", "message": "Not found.", "details": None}}, status=404)
        audit("applicant.download", actor=request.user, target=application, request=request, file=document.kind)
        response = FileResponse(document.file.open("rb"), content_type=document.content_type, as_attachment=True, filename=document.original_name)
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response
