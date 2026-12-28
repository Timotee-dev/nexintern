from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class ApplicationStatus(models.TextChoices):
    DISCOVERED = "DISCOVERED"
    RESEARCHING = "RESEARCHING"
    MATCHED = "MATCHED"
    DOCUMENTS_PREPARED = "DOCUMENTS_PREPARED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    INTERVIEW_INVITED = "INTERVIEW_INVITED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    FAILED = "FAILED"


class Application(BaseModel):
    student = models.ForeignKey("students.StudentProfile", on_delete=models.CASCADE, related_name="applications")
    opportunity = models.ForeignKey("opportunities.Opportunity", on_delete=models.PROTECT, related_name="applications")
    status = models.CharField(max_length=20, choices=ApplicationStatus.choices, default=ApplicationStatus.DISCOVERED, db_index=True)
    match_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)  # set only by the matching engine
    match_explanation = models.JSONField(null=True, blank=True)  # per-factor breakdown behind match_score
    next_action = models.CharField(max_length=255, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "applications"
        constraints = [models.UniqueConstraint(fields=["student", "opportunity"], name="uniq_application_per_opportunity")]
        indexes = [models.Index(fields=["student", "status"])]


class ApplicationDocument(BaseModel):
    """An immutable version of something sent (or to be sent) with an application."""

    class Kind(models.TextChoices):
        CV = "CV"
        COVER_LETTER = "COVER_LETTER"
        SIWES_LETTER = "SIWES_LETTER"
        EMAIL_BODY = "EMAIL_BODY"
        SUPPORTING = "SUPPORTING"
        CALL_SCRIPT = "CALL_SCRIPT"

    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    version = models.PositiveIntegerField(default=1)
    content = models.TextField(blank=True)  # text documents
    file = models.FileField(upload_to="application-documents/%Y/%m/", blank=True)  # PDFs / uploads
    sha256 = models.CharField(max_length=64)
    source_document = models.ForeignKey("students.StudentDocument", null=True, blank=True, on_delete=models.SET_NULL)
    ai_generation = models.ForeignKey("ai_engine.AIGeneration", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta(BaseModel.Meta):
        db_table = "application_documents"
        constraints = [models.UniqueConstraint(fields=["application", "kind", "version"], name="uniq_application_document_version")]


class ApplicationSubmission(BaseModel):
    """One attempt to deliver an approved application through a real channel, with its evidence."""

    class Channel(models.TextChoices):
        EMAIL = "EMAIL"
        WEB_FORM = "WEB_FORM"
        PLATFORM = "PLATFORM"
        MANUAL = "MANUAL", "Student submitted it themselves"

    class Status(models.TextChoices):
        PENDING = "PENDING"
        SENT = "SENT"  # provider accepted it (e.g. Gmail returned a message id)
        CONFIRMED = "CONFIRMED"  # recipient-side confirmation captured
        FAILED = "FAILED"

    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="submissions")
    approval = models.ForeignKey("agents.AgentApproval", on_delete=models.PROTECT, related_name="submissions")
    channel = models.CharField(max_length=12, choices=Channel.choices)
    destination = models.CharField(max_length=1000)
    idempotency_key = models.CharField(max_length=200, unique=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    provider_reference = models.CharField(max_length=255, blank=True)
    evidence = models.JSONField(default=dict, blank=True)  # provider response, confirmation text, screenshot path
    documents = models.ManyToManyField(ApplicationDocument, related_name="submissions", blank=True)
    error = models.TextField(blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "application_submissions"


class ApplicationEvent(BaseModel):
    class ActorType(models.TextChoices):
        STUDENT = "STUDENT"
        EMPLOYER = "EMPLOYER"
        AGENT = "AGENT"
        ADMIN = "ADMIN"
        SYSTEM = "SYSTEM"

    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="events")
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    actor_type = models.CharField(max_length=10, choices=ActorType.choices)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    note = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "application_events"
        ordering = ["created_at"]


class Interview(BaseModel):
    class Status(models.TextChoices):
        PROPOSED = "PROPOSED"
        CONFIRMED = "CONFIRMED"
        COMPLETED = "COMPLETED"
        CANCELLED = "CANCELLED"

    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="interviews")
    scheduled_at = models.DateTimeField(null=True, blank=True)
    mode = models.CharField(max_length=20, blank=True)  # physical / phone / video
    location = models.CharField(max_length=500, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PROPOSED)

    class Meta(BaseModel.Meta):
        db_table = "interviews"


class Offer(BaseModel):
    class Status(models.TextChoices):
        EXTENDED = "EXTENDED"
        ACCEPTED = "ACCEPTED"
        DECLINED = "DECLINED"
        WITHDRAWN = "WITHDRAWN"

    application = models.OneToOneField(Application, on_delete=models.CASCADE, related_name="offer")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.EXTENDED)
    letter = models.FileField(upload_to="offer-letters/%Y/%m/", blank=True)
    start_date = models.DateField(null=True, blank=True)
    verified_by_university_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "offers"
