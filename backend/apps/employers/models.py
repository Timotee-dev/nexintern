from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class EmployerProfile(BaseModel):
    """An employer user's membership of one organization. Access to applications flows through `company`."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="employer_profile")
    company = models.ForeignKey("companies.Company", null=True, blank=True, on_delete=models.SET_NULL, related_name="employer_profiles")
    job_title = models.CharField(max_length=120, blank=True)
    is_company_admin = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "employer_profiles"
