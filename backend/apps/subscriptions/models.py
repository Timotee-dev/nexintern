from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class Plan(BaseModel):
    """Prices and limits are rows, not code. Change them in the database, not in a deploy."""

    class Audience(models.TextChoices):
        STUDENT = "STUDENT"
        EMPLOYER = "EMPLOYER"
        INSTITUTION = "INSTITUTION"

    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    audience = models.CharField(max_length=12, choices=Audience.choices, default=Audience.STUDENT)
    price_minor = models.PositiveIntegerField(default=0)  # kobo for NGN
    currency = models.CharField(max_length=3, default="NGN")
    interval = models.CharField(max_length=10, default="month")
    # {"ai_tasks": 10, "applications": 5, "email_monitoring": false, ...}: keys evolve with the product.
    limits = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "plans"
        ordering = ["price_minor"]


class Subscription(BaseModel):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"
        PAST_DUE = "PAST_DUE"
        CANCELLED = "CANCELLED"
        EXPIRED = "EXPIRED"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscriptions")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="subscriptions")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    current_period_start = models.DateTimeField()
    current_period_end = models.DateTimeField()
    provider = models.CharField(max_length=20, blank=True)  # paystack / flutterwave
    provider_reference = models.CharField(max_length=255, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "subscriptions"
        indexes = [models.Index(fields=["user", "status"])]


class Payment(BaseModel):
    class Status(models.TextChoices):
        PENDING = "PENDING"
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"
        REFUNDED = "REFUNDED"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payments")
    subscription = models.ForeignKey(Subscription, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments")
    provider = models.CharField(max_length=20)
    reference = models.CharField(max_length=255, unique=True)
    amount_minor = models.PositiveIntegerField()
    currency = models.CharField(max_length=3, default="NGN")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    paid_at = models.DateTimeField(null=True, blank=True)
    provider_payload = models.JSONField(default=dict, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "payments"
