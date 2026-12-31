"""
Autonomous mode. A student who switches it on (and has Gmail connected) lets NEXINTERN send each written email
straight away, and releases the ones already waiting. Only real email sends are released this way: applications that
need the student to apply on a website, or by phone, still wait for them. The daily send limit always applies.
"""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.integrations.models import EmailAccount

from .models import AgentApproval, AutoSearch

KIND = "application_submission"


def enabled_for(user) -> bool:
    auto = AutoSearch.objects.filter(user=user).first()
    return bool(auto and auto.auto_send and EmailAccount.objects.filter(user=user, status=EmailAccount.Status.CONNECTED).exists())


def room_today(user) -> int:
    sent = AgentApproval.objects.filter(user=user, kind=KIND, status=AgentApproval.Status.APPROVED,
                                        decided_at__gte=timezone.now() - timedelta(hours=24)).count()
    return max(0, settings.EMAIL_DAILY_SEND_LIMIT - sent)


def is_email(approval) -> bool:
    return (approval.payload or {}).get("channel") == "EMAIL"


def is_trusted(approval) -> bool:
    """Only addresses likely to arrive are sent without the student reading them; the rest wait for her."""
    from apps.companies.models import CompanyContact
    from apps.opportunities.services import is_trusted_address

    payload = approval.payload or {}
    contact = (CompanyContact.objects.select_related("company")
               .filter(company_id=(payload.get("company") or {}).get("id"), kind="EMAIL", value=str(payload.get("destination", "")).lower()).first())
    return bool(contact and is_trusted_address(contact))


def release_waiting(user) -> int:
    """Approve every waiting email application, up to today's limit. Returns how many were released."""
    from . import engine

    released = 0
    if not enabled_for(user):
        return 0
    for approval in AgentApproval.objects.filter(user=user, kind=KIND, status=AgentApproval.Status.PENDING).order_by("created_at"):
        if released >= room_today(user):
            break
        if not is_email(approval) or not is_trusted(approval):
            continue
        try:
            engine.decide_approval(approval, user, True, "Sent automatically (autonomous mode)")
        except engine.ControlError:
            continue
        released += 1
    return released
