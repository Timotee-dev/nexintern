"""
The two product workflows.

placement.find        The student's "find me a placement" request: check the profile, search
                      the web for organisations, add companies already known, read their
                      sites, rank opportunities, write the applications and hand each one to
                      its own submission task.

applications.submit   One application: freeze exactly what would be sent, wait for the
                      student's approval of that exact content, then send it once.

Both run on the durable engine, so they survive the student going offline and worker restarts.
"""
import re
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.agents import engine
from apps.agents.engine import PermanentError, RetryableError, Step, Workflow, register
from apps.agents.models import AgentApproval, AgentTask, TERMINAL
from apps.ai_engine import llm
from apps.companies import discovery, emailcheck
from apps.companies.models import Company
from apps.companies.workflows import research_site
from apps.integrations import gmail
from apps.integrations.models import EmailAccount
from apps.notifications.models import NotificationKind, notify
from apps.opportunities import matching
from apps.opportunities.models import Opportunity
from apps.opportunities.services import classify_evidence, ensure_speculative_opportunity
from apps.students.models import StudentDocument, StudentProfile
from apps.students.management.commands.seed_reference_data import STATES
from apps.students.services import missing_for_placement

from . import documents
from .models import Application, ApplicationEvent, ApplicationSubmission
from .models import ApplicationStatus as S
from .services import SUBMISSION_APPROVAL_KIND, transition

PLACEMENT = "placement.find"
SUBMIT = "applications.submit"
AGENT = ApplicationEvent.ActorType.AGENT
K = documents.K


def move(application, status, note=""):
    """Idempotent transition: a step that re-runs after a crash must not trip over its own earlier work."""
    application.refresh_from_db()
    if application.status != status:
        transition(application, status, actor_type=AGENT, note=note)


def _profile_of(ctx) -> StudentProfile:
    profile = StudentProfile.objects.select_related("user", "preference", "university", "department").filter(user=ctx.task.user).first()
    if profile is None:
        raise PermanentError("Only students can run a placement search.")
    return profile


# === placement.find ===========================================================
def default_request(profile) -> str:
    """What to look for when the student wrote nothing: built from her own profile, so the search names her states and
    her field and leaves out work that does not fit her course."""
    preference = profile.preference
    bits = [f"I need a {preference.duration_months}-month" if preference.duration_months else "I need a", f"{'SIWES' if preference.placement_type != 'INTERNSHIP' else 'internship'} placement"]
    states = list(preference.preferred_states)
    if states:
        bits.append("in " + ", ".join(states[:4]))
    text = " ".join(bits) + "."
    if profile.course_of_study:
        text += f" I study {profile.course_of_study}" + (f" ({profile.academic_level} level)" if profile.academic_level else "") + "."
    if discovery.field_of(profile.course_of_study) != "ict":
        text += " Not software or IT roles."
    return text


_JOB_WORDS = re.compile(r"\b(remote|work from home|wfh|full[- ]?time job|part[- ]?time job|freelance|a job|jobs|junior developer|developer role|paid role)\b", re.I)
_PLACEMENT_WORDS = re.compile(r"\b(siwes|it placement|industrial training|internship|intern|attachment|placement)\b", re.I)


def wants_job(text: str) -> bool:
    """The student wrote 'remote' or 'job' and did not ask for SIWES or an internship: they want a job, whatever the selector says."""
    return bool(_JOB_WORDS.search(text or "")) and not _PLACEMENT_WORDS.search(text or "")


def _check_profile(ctx):
    profile = _profile_of(ctx)
    mode = str(ctx.input.get("mode", "")).upper()
    if wants_job(str(ctx.input.get("request_text", ""))):
        mode = "JOB"
    preference = getattr(profile, "preference", None)
    if preference and mode in ("SIWES", "JOB"):  # the choice made on the assistant page: it decides what is searched, and everything after it (matching, emails, CV)
        wanted = "JOB" if mode == "JOB" else ("SIWES" if preference.placement_type == "JOB" else preference.placement_type)
        if preference.placement_type != wanted:
            preference.placement_type = wanted
            preference.save(update_fields=["placement_type", "updated_at"])
    missing = missing_for_placement(profile)
    if missing:
        raise PermanentError("Complete your profile first. Still needed: " + ", ".join(missing))
    preference = profile.preference
    request_text = str(ctx.input.get("request_text", "")).strip() or (default_request(profile) if preference.placement_type != "JOB" else "")
    asked = discovery.parse_request(ctx, request_text)
    focus = bool(asked["states"])  # the student named a state in their own words: that state first, in depth
    if preference.placement_type == "JOB":
        return {"states": [], "roles": asked["roles"], "focus": False, "industries": [], "nationwide": False, "placement_type": "JOB",
                "request": request_text[:2000]}
    nationwide = False if focus else ctx.input.get("nationwide", settings.PLACEMENT_NATIONWIDE)
    return {"states": asked["states"] or preference.preferred_states, "roles": asked["roles"], "focus": focus, "course": profile.course_of_study,
            "industries": preference.preferred_industries, "nationwide": bool(nationwide),
            "placement_type": preference.placement_type, "request": request_text[:2000]}


def _discover(ctx):
    """Go out and look: web search for organisations in the student's states and field."""
    profile = _profile_of(ctx)
    if ctx.outputs["check_profile"].get("placement_type") == "JOB":
        from apps.opportunities import remote_jobs
        return remote_jobs.discover(ctx, profile, ctx.outputs["check_profile"].get("roles", []))
    return discovery.discover(ctx, ctx.outputs["check_profile"], profile.course_of_study)


def _select_companies(ctx):
    wanted, where = ctx.outputs["check_profile"], Q()
    for state in wanted["states"]:
        where |= Q(locations__state__iexact=state)
    for industry in wanted["industries"]:
        where |= Q(industry__iexact=industry)
    if wanted.get("nationwide"):
        where = Q()  # all of Nigeria, every sector
    found = (ctx.outputs.get("discover") or {}).get("company_ids", [])  # discovery is optional: absent if it failed
    profile = _profile_of(ctx)
    already = set(profile.applications.exclude(status=S.DISCOVERED).values_list("opportunity__company_id", flat=True))  # never write to the same place twice
    is_job = wanted.get("placement_type") == "JOB"
    known = [] if is_job else (Company.objects.filter(where, deleted_at__isnull=True).exclude(verification_status="REJECTED").exclude(pk__in=already)
             .distinct().order_by("created_at")[:60])
    found = [i for i in found if i not in {str(a) for a in already}]
    ids = list(dict.fromkeys([*found, *(str(c.pk) for c in known)]))  # newly found first, so they get read first
    return {"company_ids": ids, "from_web_search": len(found), "already_known": len(ids) - len(found)}


def _research(ctx):
    if ctx.outputs["check_profile"].get("placement_type") == "JOB":  # job postings were read at discovery; there is no site to research
        ids = ctx.outputs["select_companies"]["company_ids"]
        return {"researched": [], "skipped": [], "opportunities_available": Opportunity.objects.filter(company_id__in=ids, kind=Opportunity.Kind.JOB, status="OPEN").count()}
    stale_before = timezone.now() - timedelta(days=settings.RESEARCH_FRESH_DAYS)
    researched, skipped, opportunities, budget = [], [], 0, settings.PLACEMENT_MAX_RESEARCH
    check_budget = settings.EMAIL_CHECK_PER_RUN if settings.EMAIL_CHECK_ENABLED else 0
    states = ctx.outputs["check_profile"]["states"]
    ids = ctx.outputs["select_companies"]["company_ids"]
    companies = {str(c.pk): c for c in Company.objects.filter(pk__in=ids)}
    for company in (companies[i] for i in ids if i in companies):
        ctx.heartbeat()
        if opportunities >= settings.PLACEMENT_RESEARCH_TARGET:
            break  # plenty of organisations with a contact address for this run
        if company.website and budget and (company.last_checked_at is None or company.last_checked_at < stale_before):
            budget -= 1
            try:
                research_site(ctx, company)
                researched.append(company.name)
            except (PermanentError, RetryableError) as exc:
                if discovery.extract_fallback(ctx, company):  # we could not fetch it; the search service read it for us
                    researched.append(company.name)
                elif not company.sources.exclude(source_type="SEARCH_API").exclude(excerpt="").exists():
                    skipped.append({"company": company.name, "reason": str(exc)[:200]})
                # else: the text the search service gave us at discovery is what the checks below use
        if discovery.came_from_search(company):
            # Found on the web, not vouched for by anyone: it must look like an employer on its own pages.
            try:
                suitable, why = discovery.looks_like_employer(company, user=ctx.task.user, task=ctx.task)
            except (PermanentError, RetryableError):
                suitable, why = False, "it could not be checked"
            if not suitable:
                skipped.append({"company": company.name, "reason": f"Set aside: {why}."})
                continue
            if not company.locations.exists():
                wide = ctx.outputs["check_profile"].get("nationwide") or (ctx.outputs.get("discover") or {}).get("widened")
                discovery.note_locations(company, [*states, *(STATES + ["Abuja"] if wide else [])])
        if check_budget > 0:
            check_budget -= emailcheck.verify_company(company, check_budget)  # only addresses we would write to, and only once a month
        opportunity = ensure_speculative_opportunity(company)
        if opportunity is None:
            if discovery.came_from_search(company):
                skipped.append({"company": company.name, "reason": "No working email address or phone number found for it."})
            continue
        opportunities += 1
        if llm.configured() and opportunity.evidence_level == Opportunity.Evidence.UNCONFIRMED:
            try:
                ctx.use_tool_call()
                classify_evidence(company, opportunity, user=ctx.task.user, task=ctx.task)
            except (PermanentError, RetryableError):
                pass  # classification is a refinement; without it the opportunity stays UNCONFIRMED
    return {"researched": researched, "skipped": skipped, "opportunities_available": opportunities}


def _match(ctx):
    profile = _profile_of(ctx)
    limit = max(1, min(int(ctx.input.get("max_applications") or settings.PLACEMENT_MAX_APPLICATIONS), settings.PLACEMENT_MAX_APPLICATIONS))
    in_progress = set(profile.applications.exclude(status=S.DISCOVERED).values_list("opportunity_id", flat=True))
    wanted = ctx.outputs["check_profile"]
    widened = bool((ctx.outputs.get("discover") or {}).get("widened"))
    ranked = matching.rank(profile, anywhere=bool(wanted.get("nationwide")) or widened, states=wanted["states"])
    selected = []
    for match in ranked:
        if len(selected) >= limit:
            break
        if match.opportunity.pk in in_progress or match.score < settings.PLACEMENT_MIN_SCORE:
            continue
        if (match.opportunity.kind == Opportunity.Kind.JOB) != (wanted.get("placement_type") == "JOB"):
            continue  # a job search prepares jobs; a placement search prepares placements
        if not (match.opportunity.application_email or match.opportunity.application_phone or match.opportunity.application_url) and match.opportunity.application_method != Opportunity.Method.PLATFORM:
            continue  # nowhere to send it yet
        application, _ = Application.objects.get_or_create(student=profile, opportunity=match.opportunity)
        application.match_score, application.match_explanation = match.score, match.explanation()
        application.save(update_fields=["match_score", "match_explanation", "updated_at"])
        move(application, S.MATCHED)
        selected.append({"application_id": str(application.pk), "company": match.opportunity.company.name,
                         "opportunity": match.opportunity.title, "score": match.score,
                         "evidence": match.opportunity.get_evidence_level_display()})
    return {"considered": len(ranked), "selected": selected}


def _attachment_kinds(profile):
    kinds = ([StudentDocument.Kind.CV] if profile.preference.attach_cv else []) + [StudentDocument.Kind.SIWES_LETTER]
    have = set(profile.documents.filter(kind__in=kinds, deleted_at__isnull=True).values_list("kind", flat=True))
    return [k for k in kinds if k in have]


def _prepare(ctx):
    profile = _profile_of(ctx)
    if profile.preference.attach_cv:
        documents.ensure_cv(profile)  # no CV of her own: build one from the profile so every application has one attached
    facts, prepared = documents.build_facts(profile), []
    for item in ctx.outputs["match"]["selected"]:
        ctx.heartbeat()
        application = Application.objects.select_related("opportunity__company").get(pk=item["application_id"])
        if application.status == S.MATCHED:
            opportunity = application.opportunity
            if not documents.latest(application, K.EMAIL_BODY):
                if opportunity.application_email or opportunity.application_method != opportunity.Method.PHONE:
                    ctx.use_tool_call()
                    body, generation = documents.write_email(facts, opportunity, _attachment_kinds(profile), user=ctx.task.user, task=ctx.task)
                    subject = documents.subject_for(facts, opportunity)
                    documents.add_document(application, K.EMAIL_BODY, f"Subject: {subject}\n\n{body}", ai_generation=generation)
                else:  # only a phone number is known: draft the WhatsApp / call message instead of an email
                    documents.add_document(application, K.EMAIL_BODY, f"Subject: WhatsApp or SMS message to {opportunity.company.name}\n\n{documents.template_phone_message(facts, opportunity)}")
                documents.add_document(application, K.COVER_LETTER, documents.template_cover_letter(facts, opportunity))
            if opportunity.application_phone and opportunity.application_email and not documents.latest(application, K.CALL_SCRIPT):
                documents.add_document(application, K.CALL_SCRIPT, documents.template_phone_message(facts, opportunity))  # both known: draft both
            move(application, S.DOCUMENTS_PREPARED)
        if application.status == S.DOCUMENTS_PREPARED:
            start_submission(ctx, application)
        prepared.append(item)
    if prepared:
        message = f"{len(prepared)} application(s) are written and waiting for your approval."
    else:
        searched = (ctx.outputs.get("discover") or {}).get("searched")
        message = ("The search read many websites but none showed a public email address to write to. Organisations without a website or email "
                   "cannot be reached by email; try a wider request or run it again, as each run looks at a different slice." if searched else
                   "No suitable opportunity was found yet. Web search is not switched on, so only companies already listed were considered.")
    web, research = ctx.outputs.get("discover") or {}, ctx.outputs.get("research") or {}
    return {"applications": prepared, "awaiting_your_approval": len(prepared), "message": message,
            "search": {"web_search_used": bool(web.get("searched")), "organisations_found": web.get("found", []),
                       "websites_read": research.get("researched", []), "set_aside": research.get("skipped", [])}}


def active_submission_tasks(application):
    return AgentTask.objects.filter(workflow=SUBMIT, input__application_id=str(application.pk)).exclude(status__in=TERMINAL)


def start_submission(ctx, application):
    """Start the application's submission task exactly once, even if this step is re-run."""
    def find():
        task = active_submission_tasks(application).first()
        return {"task_id": str(task.pk)} if task else None

    def start():
        return find() or {"task_id": str(engine.create_task(ctx.task.user, SUBMIT, {"application_id": str(application.pk)}).pk)}

    return ctx.action("task.start", f"submit:{application.pk}", start, verify=find)


register(Workflow(
    name=PLACEMENT, user_startable=True,
    description="Find suitable placements, write the applications and queue them for the student's approval.",
    steps=(Step("check_profile", _check_profile), Step("discover", _discover, critical=False), Step("select_companies", _select_companies),
           Step("research", _research, critical=False), Step("match", _match), Step("prepare", _prepare)),
))


# === applications.submit ======================================================
def _application(ctx) -> Application:
    application = (Application.objects.select_related("opportunity__company", "student__user")
                   .filter(pk=ctx.input.get("application_id"), student__user=ctx.task.user).first())
    if application is None:
        raise PermanentError("Application not found.")
    return application


def _freeze(ctx):
    application = _application(ctx)
    if application.status not in (S.DOCUMENTS_PREPARED, S.AWAITING_APPROVAL):
        raise PermanentError(f"This application is {application.status}; it cannot be submitted from here.")
    opportunity, company, user = application.opportunity, application.opportunity.company, ctx.task.user
    wants_cv = application.student.preference.attach_cv
    if wants_cv:
        documents.ensure_cv(application.student)  # keeps a built CV in step with the profile until the moment it is frozen for approval
    email_doc, cover = documents.latest(application, K.EMAIL_BODY), documents.latest(application, K.COVER_LETTER)
    if email_doc is None:
        raise PermanentError("The application has no message to send.")
    subject, body = documents.split_subject(email_doc.content)
    attachments = []
    for kind in ((StudentDocument.Kind.CV,) if wants_cv else ()) + (StudentDocument.Kind.SIWES_LETTER,):
        document = application.student.documents.filter(kind=kind, deleted_at__isnull=True).order_by("-created_at").first()
        if document:
            attachments.append({"document_id": str(document.pk), "kind": kind, "name": document.original_name, "sha256": document.sha256})
    account = EmailAccount.objects.filter(user=user, status=EmailAccount.Status.CONNECTED).order_by("-created_at").first()
    by_email = bool(opportunity.application_email)
    on_platform = opportunity.application_method == Opportunity.Method.PLATFORM
    if on_platform:
        channel, destination, account = ApplicationSubmission.Channel.PLATFORM, f"{company.name} (employer on NEXINTERN)", None
    else:
        channel = ApplicationSubmission.Channel.EMAIL if (by_email and account) else ApplicationSubmission.Channel.MANUAL
        destination = opportunity.application_email or opportunity.application_url or opportunity.application_phone
    payload = {
        "application_id": str(application.pk),
        "company": {"id": str(company.pk), "name": company.name, "verification": company.get_verification_status_display()},
        "opportunity": {"id": str(opportunity.pk), "title": opportunity.title, "evidence": opportunity.get_evidence_level_display()},
        "channel": channel,
        "method": opportunity.application_method,
        "destination": destination,
        "send_from": account.email_address if account else user.email,
        "email_account_id": str(account.pk) if account else None,
        "subject": subject, "body": body,
        "message_document": {"id": str(email_doc.pk), "version": email_doc.version, "sha256": email_doc.sha256},
        "cover_letter": {"id": str(cover.pk), "version": cover.version, "sha256": cover.sha256, "text": cover.content} if cover else None,
        "attachments": attachments,
        "personal_information_shared": ["full name", "email address", "phone number", "institution", "course and level",
                                        "skills and projects in the message"] + [{"CV": "your CV", "SIWES_LETTER": "your SIWES introduction letter"}.get(a["kind"], "an attached file") for a in attachments],
    }
    move(application, S.AWAITING_APPROVAL)
    return payload


def _auto_approve(ctx, application):
    """Autonomous mode: approve a real email send at once, inside today's limit. Everything else waits for the student."""
    from apps.agents import autosend

    approval = ctx.request_approval(SUBMISSION_APPROVAL_KIND, ctx.outputs["freeze"], application=application,
                                    expires_in=timedelta(days=settings.APPROVAL_VALID_DAYS))
    if (approval.status == AgentApproval.Status.PENDING and autosend.is_email(approval) and autosend.is_trusted(approval)
            and autosend.enabled_for(ctx.task.user) and autosend.room_today(ctx.task.user) > 0):
        approval.status, approval.decided_at = AgentApproval.Status.APPROVED, timezone.now()
        approval.decision_note = "Sent automatically (autonomous mode)"
        approval.save(update_fields=["status", "decided_at", "decision_note", "updated_at"])


def _approve(ctx):
    application = _application(ctx)
    _auto_approve(ctx, application)
    approval = ctx.require_approval(SUBMISSION_APPROVAL_KIND, ctx.outputs["freeze"], application=application,
                                    expires_in=timedelta(days=settings.APPROVAL_VALID_DAYS))
    if approval.status == AgentApproval.Status.APPROVED:
        move(application, S.APPROVED, note="Approved by the student")
        return {"approved": True, "approval_id": str(approval.pk)}
    if application.status == S.AWAITING_APPROVAL:
        move(application, S.DOCUMENTS_PREPARED, note="The student declined to send this version")
    return {"approved": False}


def _attachment_files(application, payload):
    files = []
    for item in payload["attachments"]:
        document = application.student.documents.filter(pk=item["document_id"], deleted_at__isnull=True).first()
        if document is None or document.sha256 != item["sha256"]:
            raise PermanentError(f"The approved file '{item['name']}' has since been removed or changed; approval no longer applies.")
        with document.file.open("rb") as handle:
            files.append((item["name"], handle.read(), document.content_type))
    if payload["cover_letter"]:
        cover = application.documents.get(pk=payload["cover_letter"]["id"])
        files.append(("Cover letter.pdf", documents.text_pdf(cover.content, "Cover letter"), "application/pdf"))
    return files


def _send(ctx):
    application, payload = _application(ctx), ctx.outputs["freeze"]
    if not ctx.outputs["approve"]["approved"]:
        return {"submitted": False, "reason": "declined"}
    if payload["channel"] == ApplicationSubmission.Channel.MANUAL:
        phone_only = payload["method"] == Opportunity.Method.PHONE
        application.next_action = (f"Contact {payload['destination']} by WhatsApp or phone with this message, then confirm it here." if phone_only
                                   else f"Open {payload['destination']}, apply with this message and your CV, then confirm it here." if str(payload["destination"]).startswith("http")
                                   else f"Send this application yourself to {payload['destination']}, then confirm it here.")
        application.save(update_fields=["next_action", "updated_at"])
        return {"submitted": False, "manual": True, "destination": payload["destination"]}

    approval = AgentApproval.objects.get(pk=ctx.outputs["approve"]["approval_id"])
    if payload["channel"] == ApplicationSubmission.Channel.PLATFORM:
        return _deliver_on_platform(ctx, application, approval, payload)
    account = EmailAccount.objects.filter(pk=payload["email_account_id"], user=ctx.task.user).first()
    submission, _ = ApplicationSubmission.objects.get_or_create(
        idempotency_key=f"{ctx.task.pk}:send",
        defaults={"application": application, "approval": approval, "channel": payload["channel"], "destination": payload["destination"]},
    )
    application.refresh_from_db()
    if application.status == S.APPROVED:  # on a re-run after a crash it may already be further along
        move(application, S.SUBMITTING)
    try:
        if account is None:
            raise PermanentError("The email account this was approved for is no longer connected.")
        files = _attachment_files(application, payload)
        receipt = ctx.action(
            "email.send", "send",
            lambda: gmail.send_message(account, payload["destination"], payload["subject"], payload["body"], files),
            request={"to": payload["destination"], "subject": payload["subject"], "message_sha256": payload["message_document"]["sha256"]},
        )
    except PermanentError as exc:
        submission.status, submission.error, submission.completed_at = ApplicationSubmission.Status.FAILED, str(exc), timezone.now()
        submission.save()
        move(application, S.FAILED, note=str(exc))
        raise
    submission.status, submission.provider_reference = ApplicationSubmission.Status.SENT, receipt["gmail_message_id"]
    submission.evidence, submission.completed_at = receipt, timezone.now()
    submission.save()
    submission.documents.set(application.documents.filter(pk__in=[d["id"] for d in (payload["message_document"], payload["cover_letter"]) if d]))
    application.next_action = "Wait for a reply."
    application.save(update_fields=["next_action", "updated_at"])
    move(application, S.SUBMITTED, note=f"Sent from {receipt['from']} to {receipt['to']}")
    notify(ctx.task.user, NotificationKind.APPLICATION_SUBMITTED, f"Application sent to {payload['company']['name']}",
           data={"application_id": str(application.pk)})
    return {"submitted": True, "gmail_message_id": receipt["gmail_message_id"], "sent_at": receipt["sent_at"]}


def _deliver_on_platform(ctx, application, approval, payload):
    """The employer recruits on NEXINTERN, so delivery is a database fact: it is in their applicant list."""
    opportunity = application.opportunity
    if opportunity.status != Opportunity.Status.OPEN:
        move(application, S.SUBMITTING)
        move(application, S.FAILED, note="The employer closed this opportunity before the application was sent")
        raise PermanentError("The employer has closed this opportunity.")
    submission, _ = ApplicationSubmission.objects.get_or_create(
        idempotency_key=f"{ctx.task.pk}:send",
        defaults={"application": application, "approval": approval, "channel": payload["channel"], "destination": payload["destination"]},
    )
    application.refresh_from_db()
    if application.status == S.APPROVED:
        move(application, S.SUBMITTING)
    receipt = ctx.action("platform.deliver", "send", lambda: {"delivered_at": timezone.now().isoformat()},
                         verify=lambda: {"delivered_at": timezone.now().isoformat()})  # safe to repeat: nothing leaves the platform
    submission.status, submission.completed_at = ApplicationSubmission.Status.CONFIRMED, timezone.now()
    submission.provider_reference = f"platform:{application.pk}"
    submission.evidence = {"basis": "delivered_to_employer_portal", "company_id": payload["company"]["id"], **receipt}
    submission.save()
    submission.documents.set(application.documents.filter(pk__in=[d["id"] for d in (payload["message_document"], payload["cover_letter"]) if d]))
    application.next_action = "Wait for the employer's response."
    application.save(update_fields=["next_action", "updated_at"])
    move(application, S.SUBMITTED, note=f"Delivered to {payload['company']['name']} on NEXINTERN")
    notify(ctx.task.user, NotificationKind.APPLICATION_SUBMITTED, f"Application delivered to {payload['company']['name']}",
           data={"application_id": str(application.pk)})
    for employer in opportunity.company.employer_profiles.filter(verified_at__isnull=False).select_related("user"):
        notify(employer.user, NotificationKind.NEW_APPLICANT, f"New applicant for {opportunity.title}", data={"application_id": str(application.pk)})
    return {"submitted": True, "channel": "PLATFORM", "delivered_at": receipt["delivered_at"]}


register(Workflow(
    name=SUBMIT,
    description="Freeze one application, wait for the student's approval of exactly that content, then send it once.",
    steps=(Step("freeze", _freeze), Step("approve", _approve), Step("send", _send)),
))
