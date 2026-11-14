"""
A person's rights over their data: get a copy, and have it erased.

Deletion removes or anonymises everything that identifies the person. What stays is the
minimum others legitimately rely on: that an application existed and what happened to it
(an employer's recruitment record), and the audit trail, both no longer tied to a name.
"""
import uuid

from django.db import transaction
from django.utils import timezone

from apps.agents import engine
from apps.agents.models import TERMINAL, AgentApproval, AgentTask


def export_user(user) -> dict:
    data = {
        "account": {"email": user.email, "full_name": user.full_name, "phone": user.phone, "role": user.role,
                    "created_at": user.created_at, "email_verified_at": user.email_verified_at},
        "consents": list(user.consents.values("kind", "version", "created_at", "withdrawn_at")),
        "notifications": list(user.notifications.values("kind", "title", "body", "created_at", "read_at")),
        "email_accounts": list(user.email_accounts.values("provider", "email_address", "status", "created_at")),
        "agent_tasks": list(user.agent_tasks.values("workflow", "status", "input", "result", "created_at", "finished_at")),
        "approvals": list(user.agent_approvals.values("kind", "status", "payload", "created_at", "decided_at")),
    }
    profile = getattr(user, "student_profile", None)
    if profile:
        preference = getattr(profile, "preference", None)
        data["student_profile"] = {
            "institution": profile.university.name if profile.university_id else None,
            "department": profile.department.name if profile.department_id else None,
            "course_of_study": profile.course_of_study, "academic_level": profile.academic_level,
            "matric_number": profile.matric_number, "state_of_residence": profile.state_of_residence,
            "bio": profile.bio, "interests": profile.interests,
            "preferences": preference and {
                "placement_type": preference.placement_type, "duration_months": preference.duration_months,
                "expected_start_date": preference.expected_start_date, "preferred_states": preference.preferred_states,
                "preferred_industries": preference.preferred_industries, "remote_ok": preference.remote_ok},
            "skills": [{"name": s.skill.name, "level": s.level, "confirmed": s.confirmed, "source": s.source}
                       for s in profile.skills.select_related("skill")],
            "experiences": list(profile.experiences.values("kind", "title", "organization", "description", "start_date", "end_date")),
            "documents": list(profile.documents.filter(deleted_at__isnull=True).values("kind", "original_name", "size_bytes", "created_at", "extracted_text")),
            "logbook": list(profile.logbook_entries.values("week", "date", "activities", "skills_learned", "challenges")),
            "applications": [
                {"company": a.opportunity.company.name, "opportunity": a.opportunity.title, "status": a.status,
                 "match_score": a.match_score, "submitted_at": a.submitted_at,
                 "documents": list(a.documents.values("kind", "version", "content", "created_at")),
                 "history": list(a.events.values("from_status", "to_status", "actor_type", "note", "created_at"))}
                for a in profile.applications.select_related("opportunity__company")
            ],
        }
    employer = getattr(user, "employer_profile", None)
    if employer:
        data["employer_profile"] = {"company": employer.company.name if employer.company_id else None, "job_title": employer.job_title,
                                    "verified_at": employer.verified_at}
    return data


@transaction.atomic
def delete_account(user) -> None:
    from apps.applications.models import ApplicationEvent
    from apps.applications.models import ApplicationStatus as S
    from apps.applications.services import ALLOWED, transition
    from apps.integrations import gmail
    from apps.opportunities.models import Opportunity

    now = timezone.now()
    for task in AgentTask.objects.filter(user=user).exclude(status__in=TERMINAL):
        engine.cancel_task(task)
    AgentApproval.objects.filter(user=user, status=AgentApproval.Status.PENDING).update(status=AgentApproval.Status.EXPIRED, decided_at=now)
    AgentApproval.objects.filter(user=user).update(payload={})  # frozen copies of messages and contact details
    AgentTask.objects.filter(user=user).update(input={}, result=None, last_error="")
    for account in user.email_accounts.all():
        gmail.disconnect(account)  # revoke at Google and wipe tokens
    user.email_accounts.all().delete()
    user.notifications.all().delete()
    user.notification_preferences.all().delete()
    user.ai_generations.update(output_text="", output_structured=None, input_summary={})

    profile = getattr(user, "student_profile", None)
    if profile:
        for application in profile.applications.all():
            if S.WITHDRAWN in ALLOWED[application.status]:
                transition(application, S.WITHDRAWN, actor_type=ApplicationEvent.ActorType.SYSTEM, note="Account deleted")
            application.documents.update(content="")
            application.match_explanation, application.next_action = None, ""
            application.save(update_fields=["match_explanation", "next_action", "updated_at"])
        for document in profile.documents.all():
            if document.file:
                document.file.delete(save=False)
            document.deleted_at, document.extracted_text, document.original_name = now, "", "deleted"
            document.save()
        profile.skills.all().delete()
        profile.experiences.all().delete()
        profile.logbook_entries.all().delete()
        if hasattr(profile, "preference"):
            profile.preference.delete()
        for field in ("course_of_study", "academic_level", "matric_number", "state_of_residence", "bio", "interests"):
            setattr(profile, field, "")
        profile.university = profile.department = None
        profile.save()

    employer = getattr(user, "employer_profile", None)
    if employer and employer.company_id:
        # Without anyone to run them, the account's postings must stop taking applications.
        if not employer.company.employer_profiles.exclude(pk=employer.pk).exists():
            Opportunity.objects.filter(company=employer.company, posted_by=user, status=Opportunity.Status.OPEN).update(status=Opportunity.Status.CLOSED)
        employer.delete()

    user.consents.filter(withdrawn_at__isnull=True).update(withdrawn_at=now)
    user.email = f"deleted-{uuid.uuid4().hex}@deleted.invalid"
    user.full_name, user.phone = "Deleted user", ""
    user.is_active, user.deleted_at = False, now
    user.set_unusable_password()
    user.save()
