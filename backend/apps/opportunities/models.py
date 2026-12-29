from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class Opportunity(BaseModel):
    class Kind(models.TextChoices):
        SIWES = "SIWES"
        INTERNSHIP = "INTERNSHIP"
        GRADUATE_INTERNSHIP = "GRADUATE_INTERNSHIP"
        JOB = "JOB", "Remote job"
        SPECULATIVE = "SPECULATIVE", "Speculative application (no advertised vacancy)"

    class Evidence(models.TextChoices):
        """How sure we are that this placement exists. Shown to students verbatim; never rounded up."""

        CONFIRMED_SIWES = "CONFIRMED_SIWES", "Confirmed SIWES opportunity"
        CONFIRMED_INTERNSHIP = "CONFIRMED_INTERNSHIP", "Confirmed general internship"
        CONFIRMED_JOB = "CONFIRMED_JOB", "Advertised job posting"
        SPECULATIVE_INVITED = "SPECULATIVE_INVITED", "Company publicly invites speculative applications"
        UNCONFIRMED = "UNCONFIRMED", "Potentially suitable; no confirmed availability"
        UNVERIFIED = "UNVERIFIED", "Unverified information"

    class WorkMode(models.TextChoices):
        ONSITE = "ONSITE"
        REMOTE = "REMOTE"
        HYBRID = "HYBRID"

    class Method(models.TextChoices):
        PLATFORM = "PLATFORM", "Apply on NEXINTERN"
        EMAIL = "EMAIL"
        WEB_FORM = "WEB_FORM"
        PHONE = "PHONE", "Call or WhatsApp"
        IN_PERSON = "IN_PERSON"
        UNKNOWN = "UNKNOWN"

    class Status(models.TextChoices):
        DRAFT = "DRAFT"
        OPEN = "OPEN"
        CLOSED = "CLOSED"

    company = models.ForeignKey("companies.Company", on_delete=models.CASCADE, related_name="opportunities")
    title = models.CharField(max_length=255)
    kind = models.CharField(max_length=24, choices=Kind.choices)
    evidence_level = models.CharField(max_length=24, choices=Evidence.choices, default=Evidence.UNVERIFIED)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    description = models.TextField(blank=True)
    requirements = models.TextField(blank=True)
    eligible_courses = models.JSONField(default=list, blank=True)  # list of course names; empty = any
    duration_months_min = models.PositiveSmallIntegerField(null=True, blank=True)
    duration_months_max = models.PositiveSmallIntegerField(null=True, blank=True)
    start_date = models.DateField(null=True, blank=True)
    deadline = models.DateField(null=True, blank=True)
    work_mode = models.CharField(max_length=8, choices=WorkMode.choices, default=WorkMode.ONSITE)
    application_method = models.CharField(max_length=12, choices=Method.choices, default=Method.UNKNOWN)
    application_url = models.URLField(max_length=1000, blank=True)
    application_email = models.EmailField(blank=True)
    application_phone = models.CharField(max_length=40, blank=True)
    source = models.ForeignKey("companies.CompanySource", null=True, blank=True, on_delete=models.SET_NULL, related_name="opportunities")
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="posted_opportunities")
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "opportunities"
        verbose_name_plural = "opportunities"
        indexes = [models.Index(fields=["status", "kind"]), models.Index(fields=["deadline"])]

    def __str__(self):
        return f"{self.title} @ {self.company}"


class OpportunitySkill(BaseModel):
    opportunity = models.ForeignKey(Opportunity, on_delete=models.CASCADE, related_name="skills")
    skill = models.ForeignKey("students.Skill", on_delete=models.CASCADE, related_name="opportunity_skills")
    required = models.BooleanField(default=False)

    class Meta(BaseModel.Meta):
        db_table = "opportunity_skills"
        constraints = [models.UniqueConstraint(fields=["opportunity", "skill"], name="uniq_opportunity_skill")]


class OpportunityLocation(BaseModel):
    opportunity = models.ForeignKey(Opportunity, on_delete=models.CASCADE, related_name="locations")
    state = models.CharField(max_length=64, db_index=True)
    city = models.CharField(max_length=100, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "opportunity_locations"
        constraints = [models.UniqueConstraint(fields=["opportunity", "state", "city"], name="uniq_opportunity_location")]
