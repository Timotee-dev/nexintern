from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class EmailAccount(BaseModel):
    class Provider(models.TextChoices):
        GMAIL = "GMAIL"

    class Status(models.TextChoices):
        CONNECTED = "CONNECTED"
        REVOKED = "REVOKED"
        ERROR = "ERROR"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="email_accounts")
    provider = models.CharField(max_length=16, choices=Provider.choices)
    email_address = models.EmailField()
    # Ciphertext only. Encryption/decryption lives in the integration service (Phase 8); no passwords, ever.
    access_token_encrypted = models.TextField(blank=True)
    refresh_token_encrypted = models.TextField(blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    scopes = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.CONNECTED)
    sync_cursor = models.CharField(max_length=255, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "email_accounts"
        constraints = [models.UniqueConstraint(fields=["user", "provider", "email_address"], name="uniq_email_account")]


class EmailMessage(BaseModel):
    class Direction(models.TextChoices):
        OUTBOUND = "OUTBOUND"
        INBOUND = "INBOUND"

    class Classification(models.TextChoices):
        UNCLASSIFIED = "UNCLASSIFIED"
        INTERVIEW_INVITATION = "INTERVIEW_INVITATION"
        ACCEPTANCE = "ACCEPTANCE"
        REJECTION = "REJECTION"
        DOCUMENT_REQUEST = "DOCUMENT_REQUEST"
        ACKNOWLEDGEMENT = "ACKNOWLEDGEMENT"
        OTHER = "OTHER"

    account = models.ForeignKey(EmailAccount, on_delete=models.CASCADE, related_name="messages")
    application = models.ForeignKey("applications.Application", null=True, blank=True, on_delete=models.SET_NULL, related_name="email_messages")
    direction = models.CharField(max_length=10, choices=Direction.choices)
    provider_message_id = models.CharField(max_length=255)
    thread_id = models.CharField(max_length=255, blank=True, db_index=True)
    from_address = models.EmailField()
    to_addresses = models.JSONField(default=list)
    subject = models.CharField(max_length=500, blank=True)
    snippet = models.TextField(blank=True)
    classification = models.CharField(max_length=24, choices=Classification.choices, default=Classification.UNCLASSIFIED)
    occurred_at = models.DateTimeField()

    class Meta(BaseModel.Meta):
        db_table = "email_messages"
        constraints = [models.UniqueConstraint(fields=["account", "provider_message_id"], name="uniq_email_message")]
