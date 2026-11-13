"""
The only place an application's status may change.

Two rules here are what stop the platform from lying to a student:
  * SUBMITTING needs the student's recorded approval of this application.
  * SUBMITTED needs a submission record that a real channel accepted.
"""
from django.db import transaction
from django.utils import timezone

from .models import Application, ApplicationEvent, ApplicationSubmission
from .models import ApplicationStatus as S

SUBMISSION_APPROVAL_KIND = "application_submission"

ALLOWED = {
    S.DISCOVERED: {S.RESEARCHING, S.MATCHED, S.WITHDRAWN},
    S.RESEARCHING: {S.MATCHED, S.FAILED, S.WITHDRAWN},
    S.MATCHED: {S.DOCUMENTS_PREPARED, S.FAILED, S.WITHDRAWN},
    S.DOCUMENTS_PREPARED: {S.AWAITING_APPROVAL, S.FAILED, S.WITHDRAWN},
    S.AWAITING_APPROVAL: {S.APPROVED, S.DOCUMENTS_PREPARED, S.WITHDRAWN},
    S.APPROVED: {S.SUBMITTING, S.AWAITING_APPROVAL, S.WITHDRAWN},
    S.SUBMITTING: {S.SUBMITTED, S.FAILED},
    S.SUBMITTED: {S.UNDER_REVIEW, S.INTERVIEW_INVITED, S.ACCEPTED, S.REJECTED, S.WITHDRAWN},
    S.UNDER_REVIEW: {S.INTERVIEW_INVITED, S.ACCEPTED, S.REJECTED, S.WITHDRAWN},
    S.INTERVIEW_INVITED: {S.UNDER_REVIEW, S.ACCEPTED, S.REJECTED, S.WITHDRAWN},
    S.ACCEPTED: {S.WITHDRAWN},
    S.FAILED: {S.AWAITING_APPROVAL, S.WITHDRAWN},
    S.REJECTED: set(),
    S.WITHDRAWN: set(),
}


class InvalidTransition(Exception):
    pass


@transaction.atomic
def transition(application, to_status, *, actor_type, actor=None, note="", metadata=None):
    app = Application.objects.select_for_update().get(pk=application.pk)
    if to_status not in ALLOWED[app.status]:
        raise InvalidTransition(f"{app.status} -> {to_status} is not allowed")

    if to_status == S.SUBMITTING:
        from apps.agents.models import AgentApproval

        if not AgentApproval.objects.filter(
            application=app, kind=SUBMISSION_APPROVAL_KIND, status=AgentApproval.Status.APPROVED
        ).exists():
            raise InvalidTransition("Cannot submit: the student has not approved this application")

    if to_status == S.SUBMITTED:
        delivered = [ApplicationSubmission.Status.SENT, ApplicationSubmission.Status.CONFIRMED]
        if not app.submissions.filter(status__in=delivered).exists():
            raise InvalidTransition("Cannot mark as submitted: no delivered submission record exists")
        app.submitted_at = app.submitted_at or timezone.now()

    ApplicationEvent.objects.create(
        application=app, from_status=app.status, to_status=to_status,
        actor_type=actor_type, actor=actor, note=note, metadata=metadata or {},
    )
    app.status = to_status
    app.save(update_fields=["status", "submitted_at", "updated_at"])
    application.status, application.submitted_at = app.status, app.submitted_at
    return app
