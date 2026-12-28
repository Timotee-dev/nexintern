from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class VerificationStatus(models.TextChoices):
    UNVERIFIED = "UNVERIFIED"
    SOURCE_CONFIRMED = "SOURCE_CONFIRMED", "Confirmed from an official public source"
    EMPLOYER_VERIFIED = "EMPLOYER_VERIFIED", "Verified employer registration"
    REJECTED = "REJECTED"


class Company(BaseModel):
    class Origin(models.TextChoices):
        DISCOVERED = "DISCOVERED", "Discovered by the platform"
        EMPLOYER_REGISTERED = "EMPLOYER_REGISTERED"

    name = models.CharField(max_length=255)
    # Identity resolution keys: one real company = one row, however many sources mention it.
    normalized_name = models.CharField(max_length=255, db_index=True)
    domain = models.CharField(max_length=255, unique=True, null=True, blank=True)
    industry = models.CharField(max_length=100, blank=True, db_index=True)
    website = models.URLField(blank=True)
    description = models.TextField(blank=True)
    headquarters = models.CharField(max_length=200, blank=True)
    origin = models.CharField(max_length=24, choices=Origin.choices, default=Origin.DISCOVERED)
    verification_status = models.CharField(max_length=20, choices=VerificationStatus.choices, default=VerificationStatus.UNVERIFIED, db_index=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "companies"
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name


class CompanyLocation(BaseModel):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="locations")
    state = models.CharField(max_length=64)
    city = models.CharField(max_length=100, blank=True)
    address = models.CharField(max_length=255, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "company_locations"
        constraints = [models.UniqueConstraint(fields=["company", "state", "city"], name="uniq_company_location")]


class CompanySource(BaseModel):
    """Evidence: where a piece of company information came from, and when we last looked."""

    class SourceType(models.TextChoices):
        OFFICIAL_WEBSITE = "OFFICIAL_WEBSITE"
        CAREER_PAGE = "CAREER_PAGE"
        SEARCH_API = "SEARCH_API"
        JOB_API = "JOB_API"
        EMPLOYER_SUBMITTED = "EMPLOYER_SUBMITTED"
        UNIVERSITY = "UNIVERSITY"
        OTHER_PUBLIC = "OTHER_PUBLIC"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="sources")
    url = models.URLField(max_length=1000)
    source_type = models.CharField(max_length=24, choices=SourceType.choices)
    title = models.CharField(max_length=300, blank=True)
    excerpt = models.TextField(blank=True)
    content_hash = models.CharField(max_length=64, blank=True)
    fetched_at = models.DateTimeField()

    class Meta(BaseModel.Meta):
        db_table = "company_sources"
        constraints = [models.UniqueConstraint(fields=["company", "url"], name="uniq_company_source_url")]


class CompanyContact(BaseModel):
    class Kind(models.TextChoices):
        EMAIL = "EMAIL"
        PHONE = "PHONE"
        WEB_FORM = "WEB_FORM"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="contacts")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    value = models.CharField(max_length=500)
    purpose = models.CharField(max_length=100, blank=True)  # "recruitment", "general"
    source = models.ForeignKey(CompanySource, null=True, blank=True, on_delete=models.SET_NULL, related_name="contacts")

    class Check(models.TextChoices):
        UNCHECKED = "UNCHECKED", "Not checked"
        VALID = "VALID", "Checked: mailbox exists"
        RISKY = "RISKY", "Could not be confirmed"
        INVALID = "INVALID", "Checked: will bounce"

    check_status = models.CharField(max_length=10, choices=Check.choices, default=Check.UNCHECKED)
    checked_at = models.DateTimeField(null=True, blank=True)
    check_detail = models.CharField(max_length=120, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "company_contacts"
        constraints = [models.UniqueConstraint(fields=["company", "kind", "value"], name="uniq_company_contact")]


class CompanyVerification(BaseModel):
    """Append-only history of verification decisions; Company.verification_status is the latest."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="verifications")
    status = models.CharField(max_length=20, choices=VerificationStatus.choices)
    method = models.CharField(max_length=100)
    evidence = models.TextField(blank=True)
    source = models.ForeignKey(CompanySource, null=True, blank=True, on_delete=models.SET_NULL)
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta(BaseModel.Meta):
        db_table = "company_verifications"
