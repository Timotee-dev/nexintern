from django.conf import settings
from django.db import models

from apps.common.models import BaseModel


class NotificationKind(models.TextChoices):
    TASK_COMPLETED = "TASK_COMPLETED"
    TASK_FAILED = "TASK_FAILED"
    APPROVAL_REQUESTED = "APPROVAL_REQUESTED"
    NEW_MATCH = "NEW_MATCH"
    APPLICATION_SUBMITTED = "APPLICATION_SUBMITTED"
    EMPLOYER_RESPONSE = "EMPLOYER_RESPONSE"
    INTERVIEW_INVITATION = "INTERVIEW_INVITATION"
    OFFER = "OFFER"
    REJECTION = "REJECTION"
    FOLLOW_UP_RECOMMENDED = "FOLLOW_UP_RECOMMENDED"
    ACTION_NEEDED = "ACTION_NEEDED"
    NEW_APPLICANT = "NEW_APPLICANT"
    SYSTEM_ALERT = "SYSTEM_ALERT"


class Notification(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=32, choices=NotificationKind.choices)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    data = models.JSONField(default=dict, blank=True)  # ids for deep-linking, e.g. {"task_id": "..."}
    read_at = models.DateTimeField(null=True, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        db_table = "notifications"
        indexes = [models.Index(fields=["user", "read_at"])]


class NotificationPreference(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notification_preferences")
    kind = models.CharField(max_length=32, choices=NotificationKind.choices)
    in_app = models.BooleanField(default=True)
    email = models.BooleanField(default=True)
    push = models.BooleanField(default=True)

    class Meta(BaseModel.Meta):
        db_table = "notification_preferences"
        constraints = [models.UniqueConstraint(fields=["user", "kind"], name="uniq_notification_preference")]


def notify(user, kind, title, body="", data=None):
    """In-app notification. Email/push delivery is layered on in the notifications phase."""
    pref = NotificationPreference.objects.filter(user=user, kind=kind).first()
    if pref and not pref.in_app:
        return None
    return Notification.objects.create(user=user, kind=kind, title=title, body=body, data=data or {})
