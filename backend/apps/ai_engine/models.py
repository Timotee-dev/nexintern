from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class AIGeneration(BaseModel):
    """One model call and what it produced. Lets any generated document be traced back to its inputs."""

    class Status(models.TextChoices):
        SUCCEEDED = "SUCCEEDED"
        FAILED = "FAILED"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_generations")
    task = models.ForeignKey("agents.AgentTask", null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_generations")
    purpose = models.CharField(max_length=64, db_index=True)  # "cover_letter", "email_classification", ...
    provider = models.CharField(max_length=40)
    model = models.CharField(max_length=80)
    prompt_hash = models.CharField(max_length=64, db_index=True)  # cache key for identical requests
    input_summary = models.JSONField(default=dict, blank=True)  # ids of the records the prompt was built from
    output_text = models.TextField(blank=True)
    output_structured = models.JSONField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices)
    error = models.TextField(blank=True)

    class Meta(BaseModel.Meta):
        db_table = "ai_generations"


class AIUsageRecord(BaseModel):
    generation = models.OneToOneField(AIGeneration, null=True, blank=True, on_delete=models.SET_NULL, related_name="usage")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_usage")
    task = models.ForeignKey("agents.AgentTask", null=True, blank=True, on_delete=models.SET_NULL, related_name="ai_usage")
    provider = models.CharField(max_length=40)
    model = models.CharField(max_length=80)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=12, decimal_places=6, default=0)

    class Meta(BaseModel.Meta):
        db_table = "ai_usage_records"
        indexes = [models.Index(fields=["user", "created_at"]), models.Index(fields=["created_at"])]
