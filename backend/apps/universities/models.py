from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class University(BaseModel):
    class Kind(models.TextChoices):
        UNIVERSITY = "UNIVERSITY"
        POLYTECHNIC = "POLYTECHNIC"
        COLLEGE = "COLLEGE"

    name = models.CharField(max_length=255, unique=True)
    short_name = models.CharField(max_length=40, blank=True)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.UNIVERSITY)
    state = models.CharField(max_length=64, blank=True)
    country = models.CharField(max_length=2, default="NG")
    is_verified = models.BooleanField(default=False)

    class Meta(BaseModel.Meta):
        db_table = "universities"
        verbose_name_plural = "universities"

    def __str__(self):
        return self.name


class Department(BaseModel):
    university = models.ForeignKey(University, on_delete=models.CASCADE, related_name="departments")
    name = models.CharField(max_length=200)
    faculty = models.CharField(max_length=200, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "departments"
        constraints = [models.UniqueConstraint(fields=["university", "name"], name="uniq_department_per_university")]

    def __str__(self):
        return f"{self.name} ({self.university.short_name or self.university.name})"


class UniversityAdminProfile(BaseModel):
    """Ties a UNIVERSITY_ADMIN user to exactly one institution: the access boundary for the university portal."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="university_admin_profile")
    university = models.ForeignKey(University, on_delete=models.CASCADE, related_name="admins")
    job_title = models.CharField(max_length=120, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "university_admin_profiles"
