from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models

from apps.common.models import BaseModel


class Role(models.TextChoices):
    STUDENT = "STUDENT", "Student"
    EMPLOYER = "EMPLOYER", "Employer"
    UNIVERSITY_ADMIN = "UNIVERSITY_ADMIN", "University administrator"
    PLATFORM_ADMIN = "PLATFORM_ADMIN", "Platform administrator"
    SUPERADMIN = "SUPERADMIN", "Platform superadministrator"


# Roles a person may choose for themselves at sign-up. Everything else is granted by an admin.
SELF_REGISTER_ROLES = {Role.STUDENT, Role.EMPLOYER}
ADMIN_ROLES = {Role.PLATFORM_ADMIN, Role.SUPERADMIN}


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("Email is required")
        user = self.model(email=self.normalize_email(email).lower(), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.update(role=Role.SUPERADMIN, is_staff=True, is_superuser=True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin, BaseModel):
    email = models.EmailField(unique=True)  # always stored lower-case
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=32, blank=True)
    role = models.CharField(max_length=24, choices=Role.choices, default=Role.STUDENT, db_index=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    deleted_at = models.DateTimeField(null=True, blank=True)  # soft delete; account deletion flow in Phase 11

    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta(BaseModel.Meta):
        db_table = "users"

    def __str__(self):
        return self.email

    @property
    def is_platform_admin(self):
        return self.role in ADMIN_ROLES


class Consent(BaseModel):
    """What a person agreed to, which version, and when. Withdrawal is recorded, not deleted."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="consents")
    kind = models.CharField(max_length=40)  # "terms_and_privacy", "university_visibility", ...
    version = models.CharField(max_length=20)
    withdrawn_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "consents"
        indexes = [models.Index(fields=["user", "kind"])]
