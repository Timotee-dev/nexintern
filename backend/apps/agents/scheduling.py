"""
Standing placement searches. Called by the worker; cheap when nothing is due.

A student with a finished profile gets a new placement search every PLACEMENT_AUTO_INTERVAL_HOURS, unless they
switched it off, one is already running, or they already have a pile of drafts waiting for them (a search that only
adds to an unread pile helps nobody).
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from . import engine
from .models import AgentApproval, AgentTask, AutoSearch

log = logging.getLogger(__name__)
ACTIVE = ("QUEUED", "INITIALIZING", "RUNNING", "WAITING_FOR_APPROVAL", "PAUSED", "RETRYING")


def start_due_searches(now=None) -> int:
    if not settings.PLACEMENT_AUTO_ENABLED:
        return 0
    now = now or timezone.now()
    due_before = now - timedelta(hours=settings.PLACEMENT_AUTO_INTERVAL_HOURS)
    users = get_user_model().objects.filter(is_active=True, student_profile__onboarding_completed_at__isnull=False)
    started = 0
    for user in users.iterator():
        auto, _ = AutoSearch.objects.get_or_create(user=user)
        if not auto.enabled or (auto.last_started_at and auto.last_started_at > due_before):
            continue
        if AgentTask.objects.filter(user=user, workflow="placement.find", status__in=ACTIVE).exists():
            continue
        waiting = AgentApproval.objects.filter(task__user=user, status="PENDING").count()
        if waiting >= settings.PLACEMENT_AUTO_PENDING_CAP:
            continue  # they have plenty to read; searching again can wait until they catch up
        try:
            engine.create_task(user, "placement.find", {"request_text": auto.focus, "max_applications": settings.PLACEMENT_MAX_APPLICATIONS,
                                                        "automatic": True})
        except Exception:  # noqa: BLE001 - one student's problem must not stop everyone else's search
            log.exception("could not start the standing search", extra={"user": str(user.pk)})
            continue
        auto.last_started_at, auto.runs = now, auto.runs + 1
        auto.save(update_fields=["last_started_at", "runs", "updated_at"])
        started += 1
    return started
