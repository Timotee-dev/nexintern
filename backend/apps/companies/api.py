from django.db.models import Q
from django.utils import timezone
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.agents import engine
from apps.audit.models import record as audit
from apps.common.api import Conflict
from apps.common.permissions import IsPlatformAdmin, ReadOnlyOrPlatformAdmin
from apps.opportunities.models import Opportunity

from . import services
from .models import Company, CompanyContact, CompanyLocation, CompanySource
from .workflows import WEBSITE_RESEARCH


class LocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyLocation
        fields = ["state", "city", "address"]


class ContactSerializer(serializers.ModelSerializer):
    source_url = serializers.CharField(source="source.url", read_only=True, default=None)

    class Meta:
        model = CompanyContact
        fields = ["kind", "value", "purpose", "source_url"]


class SourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanySource
        fields = ["url", "source_type", "title", "fetched_at"]


class CompanySerializer(serializers.ModelSerializer):
    locations = LocationSerializer(many=True, read_only=True)

    class Meta:
        model = Company
        fields = ["id", "name", "industry", "website", "description", "headquarters", "verification_status", "last_checked_at", "locations"]


class CompanyDetailSerializer(CompanySerializer):
    contacts = ContactSerializer(many=True, read_only=True)
    sources = SourceSerializer(many=True, read_only=True)

    class Meta(CompanySerializer.Meta):
        fields = [*CompanySerializer.Meta.fields, "contacts", "sources"]


class CompanyCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    website = serializers.URLField(required=False, allow_blank=True, default="")
    industry = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    description = serializers.CharField(required=False, allow_blank=True, default="")
    headquarters = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    state = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")


class CompanyViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Companies known to the platform. Filters: search, industry, state, city, verification_status."""

    permission_classes = [ReadOnlyOrPlatformAdmin]

    def get_serializer_class(self):
        return CompanyDetailSerializer if self.action == "retrieve" else CompanySerializer

    def get_queryset(self):
        params = self.request.query_params
        qs = Company.objects.filter(deleted_at__isnull=True).exclude(verification_status="REJECTED").prefetch_related("locations").order_by("name")
        if self.action == "retrieve":
            qs = qs.prefetch_related("contacts__source", "sources")
        if params.get("search"):
            qs = qs.filter(Q(name__icontains=params["search"]) | Q(description__icontains=params["search"]))
        if params.get("industry"):
            qs = qs.filter(industry__iexact=params["industry"])
        if params.get("verification_status"):
            qs = qs.filter(verification_status=params["verification_status"].upper())
        if params.get("state"):
            qs = qs.filter(locations__state__iexact=params["state"])
        if params.get("city"):
            qs = qs.filter(locations__city__iexact=params["city"])
        return qs.distinct()

    def create(self, request):
        """Admin: add a company (or get the existing record if it is already known)."""
        data = CompanyCreateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        fields = dict(data.validated_data)
        state, city = fields.pop("state"), fields.pop("city")
        company, created = services.resolve_company(fields.pop("name"), fields.pop("website"), **fields)
        if state:
            services.add_location(company, state, city)
        audit("company.add", actor=request.user, target=company, request=request, created=created)
        return Response(CompanyDetailSerializer(company).data, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=True, methods=["post"], permission_classes=[IsPlatformAdmin])
    def research(self, request, pk=None):
        """Admin: start a background task that reads the company's public website."""
        company = self.get_object()
        if not company.website:
            raise Conflict("This company has no website on record.")
        task = engine.create_task(request.user, WEBSITE_RESEARCH, {"company_id": str(company.pk)})
        audit("company.research", actor=request.user, target=company, request=request, task_id=str(task.pk))
        return Response({"task_id": str(task.pk), "status": task.status}, status=status.HTTP_202_ACCEPTED)


class OpportunitySerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.name", read_only=True)
    evidence = serializers.CharField(source="get_evidence_level_display", read_only=True)
    locations = serializers.SerializerMethodField()
    skills = serializers.SerializerMethodField()
    source_url = serializers.CharField(source="source.url", read_only=True, default=None)
    email_check = serializers.SerializerMethodField()

    class Meta:
        model = Opportunity
        fields = [
            "id", "company", "company_name", "title", "kind", "evidence_level", "evidence", "description", "requirements",
            "eligible_courses", "duration_months_min", "duration_months_max", "start_date", "deadline", "work_mode",
            "application_method", "application_url", "application_email", "email_check", "application_phone", "locations", "skills", "source_url", "last_checked_at",
        ]

    def get_email_check(self, opportunity):
        """VALID / RISKY / INVALID / UNCHECKED for the address shown, so the student knows how far to trust it."""
        if not opportunity.application_email:
            return ""
        contact = opportunity.company.contacts.filter(kind="EMAIL", value__iexact=opportunity.application_email).first()
        return contact.check_status if contact else "UNCHECKED"

    def get_locations(self, opportunity):
        return [{"state": l.state, "city": l.city} for l in opportunity.locations.all()]

    def get_skills(self, opportunity):
        return sorted(({"name": s.skill.name, "required": s.required} for s in opportunity.skills.all()), key=lambda s: s["name"])


class OpportunityViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """
    Open opportunities. Filters: search, state, city, industry, kind, evidence_level, work_mode,
    siwes=true, course, duration (months), deadline_after (YYYY-MM-DD). Closed and expired ones are hidden.
    """

    serializer_class = OpportunitySerializer

    def get_queryset(self):
        params, today = self.request.query_params, timezone.localdate()
        qs = (
            Opportunity.objects.filter(status=Opportunity.Status.OPEN, company__deleted_at__isnull=True)
            .filter(Q(deadline__isnull=True) | Q(deadline__gte=today))
            .select_related("company", "source").prefetch_related("locations", "skills__skill", "company__contacts")
            .order_by("deadline", "-created_at")
        )
        if params.get("search"):
            qs = qs.filter(Q(title__icontains=params["search"]) | Q(company__name__icontains=params["search"]) | Q(description__icontains=params["search"]))
        for param, lookup in (("kind", "kind"), ("evidence_level", "evidence_level"), ("work_mode", "work_mode")):
            if params.get(param):
                qs = qs.filter(**{lookup: params[param].upper()})
        if params.get("scope") == "jobs":
            qs = qs.filter(kind=Opportunity.Kind.JOB)
        elif params.get("scope") == "placements":
            qs = qs.exclude(kind=Opportunity.Kind.JOB)
        if params.get("siwes", "").lower() in ("1", "true", "yes"):
            qs = qs.filter(evidence_level=Opportunity.Evidence.CONFIRMED_SIWES)
        if params.get("industry"):
            qs = qs.filter(company__industry__iexact=params["industry"])
        if params.get("state"):
            qs = qs.filter(locations__state__iexact=params["state"])
        if params.get("city"):
            qs = qs.filter(locations__city__iexact=params["city"])
        if params.get("deadline_after"):
            qs = qs.filter(deadline__gte=self._date(params["deadline_after"]))
        if params.get("duration"):
            months = self._int(params["duration"])
            qs = qs.filter(Q(duration_months_min__isnull=True) | Q(duration_months_min__lte=months),
                           Q(duration_months_max__isnull=True) | Q(duration_months_max__gte=months))
        qs = qs.distinct()
        if params.get("course"):  # empty eligible_courses means "any course"
            wanted = params["course"].strip().lower()
            rows = qs.order_by().values_list("pk", "eligible_courses")
            ids = [pk for pk, courses in rows if not courses or any(wanted in c.lower() for c in courses)]
            qs = qs.filter(pk__in=ids)
        return qs

    @staticmethod
    def _date(value):
        try:
            return serializers.DateField().to_internal_value(value)
        except serializers.ValidationError:
            raise serializers.ValidationError({"deadline_after": "Use YYYY-MM-DD."}) from None

    @staticmethod
    def _int(value):
        try:
            return int(value)
        except ValueError:
            raise serializers.ValidationError({"duration": "Must be a whole number of months."}) from None
