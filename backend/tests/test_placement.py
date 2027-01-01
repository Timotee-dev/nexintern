import base64
import email
import email.policy
from unittest import mock

import requests
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.agents import engine
from apps.agents.models import AgentApproval, AgentTask, TaskStatus
from apps.applications import documents
from apps.applications.models import Application, ApplicationSubmission
from apps.applications.models import ApplicationStatus as S
from apps.integrations import gmail
from apps.integrations.models import EmailAccount
from apps.opportunities import matching
from apps.opportunities.models import Opportunity, OpportunityLocation, OpportunitySkill
from apps.students.models import StudentDocument, StudentSkill
from apps.students.services import get_or_create_skill

from .base import PlacementBase, WorkerKilled

APPS = "/api/v1/applications/"


class FakeGmail:
    """Stands in for Google's HTTP API: records what was sent, can be told to misbehave."""

    def __init__(self):
        self.sent, self.fail_with, self.status = [], None, 200

    def post(self, url, **kwargs):
        if url == gmail.SEND_URL:
            if self.fail_with:
                raise self.fail_with
            if self.status == 200:
                self.sent.append(email.message_from_bytes(base64.urlsafe_b64decode(kwargs["json"]["raw"]), policy=email.policy.default))
            return mock.Mock(status_code=self.status, json=lambda: {"id": f"gm-{len(self.sent)}", "threadId": "t-1"})
        return mock.Mock(status_code=200, json=lambda: {"access_token": "fresh", "expires_in": 3600})


class MatchingTests(PlacementBase):
    def opportunity(self, state="Lagos", **fields):
        company = self.company(fields.pop("company", "Acme Technologies"), email=None)
        defaults = {"title": "SIWES intern", "kind": "SIWES", "evidence_level": "CONFIRMED_SIWES"}
        opportunity = Opportunity.objects.create(company=company, **{**defaults, **fields})
        OpportunityLocation.objects.create(opportunity=opportunity, state=state)
        return opportunity

    def match(self, opportunity):
        student = matching.StudentSnapshot.of(self.user.student_profile)
        return matching.evaluate(student, Opportunity.objects.get(pk=opportunity.pk))

    def test_score_is_the_sum_of_its_explained_parts(self):
        opportunity = self.opportunity(eligible_courses=["Computer Science"], duration_months_min=3, duration_months_max=6)
        OpportunitySkill.objects.create(opportunity=opportunity, skill=get_or_create_skill("Python"), required=True)
        OpportunitySkill.objects.create(opportunity=opportunity, skill=get_or_create_skill("Docker"), required=True)
        result = self.match(opportunity)
        self.assertTrue(result.eligible)
        total_weight = sum(f["weight"] for f in result.factors)
        self.assertEqual(result.score, round(100 * sum(f["points"] for f in result.factors) / total_weight, 1))
        by = {f["factor"]: f for f in result.factors}
        self.assertEqual((by["course"]["value"], by["location"]["value"], by["duration"]["value"], by["skills"]["value"]), (1.0, 1.0, 1.0, 0.5))
        self.assertEqual(result.missing_skills, ["Docker"])
        self.assertTrue(all(f["reason"] for f in result.factors))
        self.assertEqual(result.score, self.match(opportunity).score)  # same inputs, same score

    def test_blockers_give_no_score_at_all(self):
        wrong_course = self.match(self.opportunity(eligible_courses=["Nursing", "Medicine"]))
        self.assertEqual((wrong_course.eligible, wrong_course.score), (False, None))
        self.assertIn("Only open to", wrong_course.blockers[0])
        graduates = self.match(self.opportunity(company="Grad Co", kind="GRADUATE_INTERNSHIP"))
        self.assertFalse(graduates.eligible)
        expired = self.match(self.opportunity(company="Late Co", deadline=timezone.localdate() - timezone.timedelta(days=1)))
        self.assertFalse(expired.eligible)

    def test_evidence_and_location_move_the_score(self):
        confirmed = self.match(self.opportunity())
        unconfirmed = self.match(self.opportunity(company="Maybe Co", kind="SPECULATIVE", evidence_level="UNCONFIRMED"))
        home_state = self.match(self.opportunity(company="Home Co", state="Ondo"))
        self.assertGreater(confirmed.score, unconfirmed.score)
        self.assertEqual(confirmed.score, home_state.score)  # Ondo is also a preferred state
        far = self.match(self.opportunity(company="Far Co", state="Kano"))
        self.assertEqual((far.eligible, far.score), (False, None))  # outside the states the student asked for
        self.assertIn("outside your preferred states", far.blockers[0])

    def test_weights_are_configuration(self):
        opportunity = self.opportunity(kind="SPECULATIVE", evidence_level="UNCONFIRMED")
        with override_settings(MATCH_WEIGHTS={"location": 1}):
            self.assertEqual(self.match(opportunity).score, 100.0)
        with override_settings(MATCH_WEIGHTS={"evidence": 1}):
            self.assertEqual(self.match(opportunity).score, 30.0)

    def test_matches_endpoint_explains_and_can_show_ineligible(self):
        self.opportunity()
        self.opportunity(company="Nurses Co", eligible_courses=["Nursing"])
        res = self.api.get("/api/v1/matches/")
        self.assertEqual(res.data["count"], 1)
        self.assertIn("factors", res.data["results"][0])
        everything = self.api.get("/api/v1/matches/?all=true").data["results"]
        self.assertEqual([r["eligible"] for r in everything], [True, False])


class DocumentTests(PlacementBase):
    def setUp(self):
        super().setUp()
        company = self.company()
        self.opportunity = Opportunity.objects.create(company=company, title="Placement", kind="SPECULATIVE", evidence_level="UNCONFIRMED")
        self.facts = documents.build_facts(self.user.student_profile)

    def test_documents_contain_only_confirmed_facts(self):
        profile = self.user.student_profile
        StudentSkill.objects.create(student=profile, skill=get_or_create_skill("Kubernetes"), confirmed=False, source="CV_EXTRACTED")
        facts = documents.build_facts(profile)
        self.assertEqual(facts["skills"], ["Django", "Python"])
        text = documents.template_email(facts, self.opportunity, ["CV"]) + documents.template_cover_letter(facts, self.opportunity)
        for expected in ("Ada Obi", "300-level Computer Science student", "University of Medical Sciences, Ondo", "6-month SIWES",
                         "March 2027", "Django and Python", "Campus voting platform", "Acme Technologies", "attached my CV"):
            self.assertIn(expected, text)
        self.assertNotIn("Kubernetes", text)
        self.assertIn("may not have an advertised opening", text)  # honest about an unconfirmed company

    def test_pdfs_are_real_pdfs(self):
        self.assertTrue(documents.cv_pdf(self.facts).startswith(b"%PDF"))
        self.assertTrue(documents.text_pdf("Dear Sir/Madam,\n\nHello <b>& goodbye").startswith(b"%PDF"))
        cv = self.api.get("/api/v1/students/me/cv.pdf")
        self.assertEqual((cv.status_code, cv["Content-Type"]), (200, "application/pdf"))

    @override_settings(LLM_API_KEY="k", LLM_MODEL_SMALL="small", LLM_MODEL_LARGE="large")
    def test_ai_draft_is_used_only_if_it_stays_within_the_facts(self):
        get_or_create_skill("Kubernetes")
        good = "Dear Hiring Team,\n\n" + "I am Ada Obi, a Computer Science student skilled in Python and Django. " * 3 + "\n\nYours faithfully,\nAda Obi"
        invented = good.replace("Python and Django", "Python, Django and Kubernetes")
        with mock.patch("apps.ai_engine.llm._call", return_value=(invented, 100, 80)):
            text, generation = documents.write_email(self.facts, self.opportunity)
        self.assertIsNone(generation)
        self.assertNotIn("Kubernetes", text)  # fell back to the template
        with mock.patch("apps.ai_engine.llm._call", return_value=(good, 100, 80)):
            text, generation = documents.write_email(self.facts, self.opportunity, ["CV"])
        self.assertEqual((text, generation.purpose), (good, "application_email"))


@override_settings(PLACEMENT_NATIONWIDE=False)
class PlacementFlowTests(PlacementBase):
    def setUp(self):
        super().setUp()
        self.acme = self.company()
        self.gmail = FakeGmail()
        self.enterContext(mock.patch.object(gmail.requests, "post", self.gmail.post))

    def connect_mailbox(self):
        return EmailAccount.objects.create(
            user=self.user, provider="GMAIL", email_address="ada.obi@gmail.com", status="CONNECTED",
            access_token_encrypted=gmail.encrypt("access"), refresh_token_encrypted=gmail.encrypt("refresh"),
            token_expires_at=timezone.now() + timezone.timedelta(hours=1),
        )

    def application(self):
        return Application.objects.get(student=self.user.student_profile)

    def approval(self):
        return AgentApproval.objects.get(application=self.application(), status="PENDING")

    def test_incomplete_profile_stops_with_a_clear_message(self):
        self.user.student_profile.skills.all().delete()
        task = self.find()
        self.assertEqual(task.status, TaskStatus.FAILED)
        self.assertIn("Still needed: skills", task.last_error)
        self.assertEqual(Application.objects.count(), 0)

    def test_a_student_with_no_cv_still_applies_with_one_built_from_her_profile(self):
        from apps.applications import documents
        from apps.students.models import StudentExperience, StudentSkill
        StudentDocument.objects.all().update(deleted_at=timezone.now())
        profile = self.user.student_profile
        profile.skills.all().update(level="beginner")
        StudentExperience.objects.create(student=profile, kind="COURSEWORK", title="Network security fundamentals")
        task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        cv = profile.documents.get(kind="CV", deleted_at__isnull=True)
        self.assertEqual(cv.original_name, documents.GENERATED_CV_NAME)
        text = documents.build_facts(profile)
        self.assertIn("Network security fundamentals", text["coursework"])
        body = self.application().documents.get(kind="EMAIL_BODY").content
        self.assertIn("my CV", body)  # the email says a CV is attached
        self.assertNotIn("My skills include", body)  # theory-only skills are never described as used
        self.assertIn("studied", body)

    def test_an_uploaded_cv_is_never_replaced_by_the_built_one(self):
        from apps.applications import documents
        before = list(StudentDocument.objects.filter(kind="CV", deleted_at__isnull=True).values_list("pk", flat=True))
        documents.ensure_cv(self.user.student_profile)
        self.assertEqual(list(StudentDocument.objects.filter(kind="CV", deleted_at__isnull=True).values_list("pk", flat=True)), before)

    def test_nothing_suitable_is_reported_honestly(self):
        self.acme.locations.all().delete()
        self.acme.industry = "Banking"
        self.acme.save()
        self.company("Kano Mills", state="Kano", industry="Manufacturing")
        task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(task.result["awaiting_your_approval"], 0)
        self.assertIn("No suitable opportunity", task.result["message"])

    def test_find_prepares_applications_and_waits_for_the_student(self):
        task = self.find(request_text="I need a six-month SIWES placement in Lagos or Ondo")
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        chosen = task.result["applications"][0]
        self.assertEqual((chosen["company"], chosen["evidence"]), ("Acme Technologies", "Potentially suitable; no confirmed availability"))
        application = self.application()
        self.assertEqual(application.status, S.AWAITING_APPROVAL)
        self.assertEqual(float(application.match_score), chosen["score"])
        self.assertTrue(application.match_explanation["factors"])
        self.assertEqual(self.gmail.sent, [])  # nothing leaves without approval

        # The student can see exactly what would be sent, where, and what personal data goes with it.
        payload = self.api.get(f"/api/v1/approvals/{self.approval().pk}/").data["payload"]
        self.assertEqual((payload["destination"], payload["channel"], payload["send_from"]), ("hr@acme.com.ng", "MANUAL", "ada@example.com"))
        self.assertIn("Ada Obi", payload["body"])
        self.assertIn("SIWES placement application: Ada Obi", payload["subject"])
        self.assertEqual([a["kind"] for a in payload["attachments"]], ["CV"])
        self.assertIn("phone number", payload["personal_information_shared"])
        self.assertTrue(payload["cover_letter"]["text"])

        detail = self.api.get(f"{APPS}{application.pk}/").data
        self.assertEqual(detail["pending_approval"], str(self.approval().pk))
        self.assertEqual([e["to_status"] for e in detail["events"]], ["MATCHED", "DOCUMENTS_PREPARED", "AWAITING_APPROVAL"])
        board = {c["column"]: len(c["applications"]) for c in self.api.get(f"{APPS}pipeline/").data["columns"]}
        self.assertEqual(board["needs_you"], 1)

    def test_running_the_search_again_does_not_duplicate_applications(self):
        self.find()
        self.find()
        self.assertEqual(Application.objects.count(), 1)
        self.assertEqual(AgentTask.objects.filter(workflow="applications.submit").count(), 1)
        self.assertEqual(AgentApproval.objects.count(), 1)

    def test_without_a_mailbox_the_student_sends_it_and_the_record_says_so(self):
        self.find()
        self.decide(self.approval())
        application = self.application()
        self.assertEqual(application.status, S.APPROVED)  # NOT submitted: the platform sent nothing
        self.assertIn("Send this application yourself to hr@acme.com.ng", application.next_action)
        self.assertEqual(ApplicationSubmission.objects.count(), 0)
        done = self.api.post(f"{APPS}{application.pk}/confirm-manual-submission/")
        self.assertEqual(done.data["status"], S.SUBMITTED)
        submission = ApplicationSubmission.objects.get()
        self.assertEqual((submission.channel, submission.evidence["basis"]), ("MANUAL", "student_statement"))

    def test_manual_confirmation_requires_approval_first(self):
        self.find()
        res = self.api.post(f"{APPS}{self.application().pk}/confirm-manual-submission/")
        self.assertEqual(res.status_code, 409)

    def test_connected_mailbox_sends_exactly_what_was_approved(self):
        self.connect_mailbox()
        self.find()
        approval = self.approval()
        self.assertEqual((approval.payload["channel"], approval.payload["send_from"]), ("EMAIL", "ada.obi@gmail.com"))
        tasks = self.decide(approval)
        self.assertEqual(tasks[0].status, TaskStatus.COMPLETED, tasks[0].last_error)
        message = self.gmail.sent[0]
        self.assertEqual((message["To"], message["From"], message["Subject"]), ("hr@acme.com.ng", "ada.obi@gmail.com", approval.payload["subject"]))
        parts = list(message.walk())
        self.assertEqual(message.get_body(("plain",)).get_content().strip(), approval.payload["body"].strip())
        self.assertEqual(sorted(p.get_filename() for p in parts if p.get_filename()), ["Cover letter.pdf", "cv.docx"])
        application = self.application()
        self.assertEqual(application.status, S.SUBMITTED)
        submission = ApplicationSubmission.objects.get()
        self.assertEqual((submission.status, submission.provider_reference, submission.approval_id), ("SENT", "gm-1", approval.pk))
        self.assertEqual(submission.documents.count(), 2)
        self.assertEqual(self.api.get(f"{APPS}?status=submitted").data["count"], 1)

    def trust_address(self, status="RISKY", value=None):
        from apps.companies.models import CompanyContact
        contacts = CompanyContact.objects.filter(kind="EMAIL")
        self.acme.__class__.objects.filter(pk=self.acme.pk).update(domain="acme.com.ng")
        if value:
            contacts.update(value=value)
        contacts.update(check_status=status)

    def test_autonomous_mode_sends_at_once_without_asking(self):
        from apps.agents.models import AutoSearch
        self.trust_address()
        self.connect_mailbox()
        AutoSearch.objects.update_or_create(user=self.user, defaults={"auto_send": True})
        self.find()
        self.assertEqual(len(self.gmail.sent), 1)
        self.assertEqual(self.application().status, S.SUBMITTED)
        self.assertEqual(AgentApproval.objects.get().decision_note, "Sent automatically (autonomous mode)")

    def test_autonomous_mode_off_still_waits(self):
        self.connect_mailbox()
        self.find()
        self.assertEqual(self.gmail.sent, [])
        self.assertEqual(self.application().status, S.AWAITING_APPROVAL)

    def test_switching_autonomous_on_sends_what_is_already_waiting(self):
        self.trust_address()
        self.connect_mailbox()
        self.find()
        self.assertEqual(self.gmail.sent, [])
        res = self.api.put("/api/v1/agents/auto-search/", {"auto_send": True}, format="json")
        self.assertEqual((res.status_code, res.data["released_now"]), (200, 1))
        self.run_workflow("applications.submit")  # the worker picks the released task up
        self.assertEqual(len(self.gmail.sent), 1)
        self.assertEqual(self.application().status, S.SUBMITTED)

    def test_autonomous_never_sends_to_a_guess_or_a_free_mail_box(self):
        from apps.agents.models import AutoSearch
        self.connect_mailbox()
        AutoSearch.objects.update_or_create(user=self.user, defaults={"auto_send": True})
        self.trust_address("UNCHECKED")  # nothing says this address works
        self.find()
        self.assertEqual((self.gmail.sent, self.application().status), ([], S.AWAITING_APPROVAL))

    def test_a_bounce_report_retires_the_address_for_everyone(self):
        from apps.companies.models import CompanyContact
        self.trust_address()
        self.connect_mailbox()
        self.find()
        self.decide(self.approval())
        res = self.api.post(f"{APPS}{self.application().pk}/bounced/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(CompanyContact.objects.get(kind="EMAIL").check_status, "INVALID")
        self.assertIn("bounced", self.application().next_action)

    def test_autonomous_needs_gmail_and_leaves_manual_applications_alone(self):
        res = self.api.put("/api/v1/agents/auto-search/", {"auto_send": True}, format="json")
        self.assertEqual(res.status_code, 400)
        self.find()  # no mailbox: the destination is MANUAL
        self.connect_mailbox()
        self.api.put("/api/v1/agents/auto-search/", {"auto_send": True}, format="json")
        self.assertEqual(self.application().status, S.AWAITING_APPROVAL)
        self.assertEqual(self.gmail.sent, [])

    def test_a_student_can_turn_the_cv_off(self):
        self.api.patch("/api/v1/students/me/", {"preference": {"attach_cv": False}}, format="json")
        self.assertFalse(self.user.student_profile.preference.__class__.objects.get(student=self.user.student_profile).attach_cv)
        self.find()
        payload = self.api.get(f"/api/v1/approvals/{self.approval().pk}/").data["payload"]
        self.assertEqual(payload["attachments"], [])
        self.assertNotIn("my CV", self.application().documents.get(kind="EMAIL_BODY").content)

    def test_an_empty_request_is_built_from_the_profile(self):
        from apps.applications import workflows
        profile = self.user.student_profile
        pref = profile.preference
        pref.preferred_states, pref.duration_months = ["Oyo"], 6
        pref.save()
        profile.course_of_study = "Medicinal Chemistry"
        profile.academic_level = "300"
        profile.save()
        text = workflows.default_request(profile)
        self.assertIn("6-month SIWES placement in Oyo", text)
        self.assertIn("Medicinal Chemistry (300 level)", text)
        self.assertIn("Not software or IT", text)
        profile.course_of_study = "Computer Science"
        self.assertNotIn("Not software or IT", workflows.default_request(profile))

    def test_a_crash_after_sending_does_not_send_twice(self):
        self.connect_mailbox()
        self.find()
        self.api.post(f"/api/v1/approvals/{self.approval().pk}/approve/")
        task = AgentTask.objects.get(workflow="applications.submit")
        with mock.patch("apps.applications.workflows.notify", side_effect=WorkerKilled()), self.assertRaises(WorkerKilled):
            engine.run_task(task.pk, "worker-a")  # dies after Gmail accepted the message
        self.assertEqual(len(self.gmail.sent), 1)
        self.expire_lease(task)
        self.assertEqual(engine.run_task(task.pk, "worker-b"), TaskStatus.COMPLETED)
        self.assertEqual(len(self.gmail.sent), 1)
        self.assertEqual(self.application().status, S.SUBMITTED)

    def test_a_timeout_is_never_retried_blindly(self):
        self.connect_mailbox()
        self.find()
        self.gmail.fail_with = requests.Timeout()
        tasks = self.decide(self.approval())
        self.assertEqual(tasks[0].status, TaskStatus.FAILED)
        self.assertIn("may or may not have been sent", tasks[0].last_error)
        self.assertEqual((self.application().status, ApplicationSubmission.objects.get().status), (S.FAILED, "FAILED"))
        self.gmail.fail_with = None
        engine.run_task(tasks[0].pk)
        self.assertEqual(self.gmail.sent, [])

    def test_gmail_outage_is_retried_and_then_sent_once(self):
        self.connect_mailbox()
        self.find()
        self.gmail.status = 503
        tasks = self.decide(self.approval())
        self.assertEqual(tasks[0].status, TaskStatus.RETRYING)
        self.gmail.status = 200
        self.make_due(tasks[0])
        self.assertEqual(engine.run_task(tasks[0].pk), TaskStatus.COMPLETED)
        self.assertEqual(len(self.gmail.sent), 1)

    def test_declining_sends_nothing(self):
        self.connect_mailbox()
        self.find()
        tasks = self.decide(self.approval(), "reject")
        self.assertEqual(tasks[0].result, {"submitted": False, "reason": "declined"})
        self.assertEqual((self.application().status, self.gmail.sent), (S.DOCUMENTS_PREPARED, []))

    def test_editing_voids_the_old_approval(self):
        self.connect_mailbox()
        self.find()
        old = self.approval()
        res = self.api.post(f"{APPS}{self.application().pk}/revise/", {"body": "Dear Hiring Team,\n\nA message I wrote myself.\n\nAda Obi"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        old.refresh_from_db()
        self.assertEqual(old.status, "EXPIRED")
        self.assertEqual(self.api.post(f"/api/v1/approvals/{old.pk}/approve/").status_code, 409)
        self.run_workflow("applications.submit")
        new = self.approval()
        self.assertIn("A message I wrote myself", new.payload["body"])
        self.decide(new)
        self.assertEqual(len(self.gmail.sent), 1)
        self.assertIn("A message I wrote myself", self.gmail.sent[0].get_body(("plain",)).get_content())

    def test_approval_lapses_if_an_approved_file_changes(self):
        self.connect_mailbox()
        self.find()
        approval = self.approval()
        StudentDocument.objects.filter(kind="CV").update(sha256="0" * 64)  # the CV is no longer the one that was approved
        tasks = self.decide(approval)
        self.assertEqual(tasks[0].status, TaskStatus.FAILED)
        self.assertIn("approval no longer applies", tasks[0].last_error)
        self.assertEqual(self.gmail.sent, [])

    def test_withdraw_stops_everything(self):
        self.connect_mailbox()
        self.find()
        approval = self.approval()
        self.assertEqual(self.api.post(f"{APPS}{self.application().pk}/withdraw/").data["status"], S.WITHDRAWN)
        self.assertEqual(self.api.post(f"/api/v1/approvals/{approval.pk}/approve/").status_code, 409)
        self.run_workflow("applications.submit")
        self.assertEqual(self.gmail.sent, [])
        self.assertEqual(AgentTask.objects.get(workflow="applications.submit").status, TaskStatus.CANCELLED)

    def test_applications_are_private(self):
        self.find()
        application = self.application()
        _, other = self.onboard("bola@example.com")
        self.assertEqual(other.get(APPS).data["count"], 0)
        for response in (other.get(f"{APPS}{application.pk}/"), other.post(f"{APPS}{application.pk}/withdraw/"),
                         other.post(f"{APPS}{application.pk}/revise/", {"body": "x"}, format="json")):
            self.assertEqual(response.status_code, 404)
        stolen = engine.create_task(other.handler._force_user, "applications.submit", {"application_id": str(application.pk)})
        self.assertEqual(engine.run_task(stolen.pk), TaskStatus.FAILED)


class CvContentTests(TestCase):
    facts = {"full_name": "A B", "email": "a@b.ng", "phone": "", "institution": "UNIMED", "department": "CS", "course": "Computer Science",
             "level": "200", "skills": ["Python", "Django"], "skill_levels": {"Python": "advanced", "Django": "beginner"}, "coursework": [],
             "projects": [{"title": "Shop", "organization": "", "description": "Built a shop. It takes orders.", "url": "", "dates": ""}],
             "certifications": [], "experience": [], "placement_type": "SIWES", "duration_months": 6, "start_date": ""}

    def setUp(self):
        from apps.students.models import Skill
        for name in ("Python", "Django", "React", "Java"):
            Skill.objects.get_or_create(slug=name.lower(), defaults={"name": name})

    def test_plain_content_without_ai(self):
        content = documents.cv_content(self.facts)
        self.assertIn("Computer Science", content["summary"])
        self.assertTrue(content["projects"]["Shop"])
        self.assertTrue(documents.cv_pdf(self.facts, content).startswith(b"%PDF"))

    def test_ai_text_that_invents_skills_is_rejected(self):
        from unittest import mock
        fake = mock.Mock(data={"summary": "A strong student who built everything in Java and React with great results for clients.", "projects": [], "experience": []})
        with mock.patch.object(documents.llm, "configured", return_value=True), mock.patch.object(documents.llm, "complete", return_value=fake):
            content = documents.cv_content(self.facts)
        self.assertNotIn("React", content["summary"])

    def test_good_ai_text_is_used(self):
        from unittest import mock
        fake = mock.Mock(data={"summary": "Computer Science student who ships Django apps and wants hands-on experience in a real engineering team.",
                               "projects": [{"title": "Shop", "bullets": ["Built an online shop that takes customer orders with Django."]}], "experience": []})
        with mock.patch.object(documents.llm, "configured", return_value=True), mock.patch.object(documents.llm, "complete", return_value=fake):
            content = documents.cv_content(self.facts)
        self.assertTrue(content["summary"].startswith("Computer Science student who ships"))
        self.assertEqual(content["projects"]["Shop"], ["Built an online shop that takes customer orders with Django."])


class RemoteJobTests(PlacementBase):
    def setUp(self):
        super().setUp()
        self.profile = self.user.student_profile
        self.profile.preference.placement_type = "JOB"
        self.profile.preference.save()

    def ctx(self):
        return mock.Mock(task=mock.Mock(user=self.user), heartbeat=lambda: None, use_tool_call=lambda: None)

    def leads(self):
        from apps.companies.discovery import Lead
        return [Lead("Backend Engineer at Acme", "https://boards.greenhouse.io/acme/jobs/1", "Remote Django role", "Remote worldwide. Python, Django."),
                Lead("10 tips for job hunting", "https://blog.example.com/tips", "tips", "")]

    def test_job_needs_no_placement_dates(self):
        from apps.students.services import missing_for_placement
        self.profile.preference.duration_months = None
        self.profile.preference.expected_start_date = None
        self.profile.preference.preferred_states = []
        self.profile.preference.save()
        self.profile.state_of_residence = ""
        self.assertEqual(missing_for_placement(self.profile), [])

    def test_discovery_keeps_only_remote_postings(self):
        from apps.opportunities import remote_jobs
        from apps.opportunities.models import Opportunity
        posting = remote_jobs.JobPosting(is_job_posting=True, company="Acme", role="Backend Engineer", remote=True, open_to_nigeria="yes",
                                         summary="Build APIs.", requirements="Python and Django")
        with override_settings(SEARCH_PROVIDER="tavily", SEARCH_API_KEY="x"), mock.patch.object(remote_jobs.discovery, "search", return_value=self.leads()), \
                mock.patch.object(remote_jobs, "_read", side_effect=lambda lead, *a: posting if "greenhouse" in lead.url else remote_jobs.JobPosting()):
            out = remote_jobs.discover(self.ctx(), self.profile, [])
        self.assertEqual(len(out["found"]), 1)
        job = Opportunity.objects.get(kind="JOB")
        self.assertEqual(job.application_url, "https://boards.greenhouse.io/acme/jobs/1")
        self.assertEqual(job.work_mode, "REMOTE")
        self.assertEqual(job.evidence_level, "CONFIRMED_JOB")
        self.assertEqual(job.application_method, "WEB_FORM")
        self.assertTrue(job.skills.filter(skill__name="Python").exists())

    def test_posting_closed_to_nigeria_is_dropped(self):
        from apps.opportunities import remote_jobs
        from apps.opportunities.models import Opportunity
        posting = remote_jobs.JobPosting(is_job_posting=True, company="Acme", role="Engineer", remote=True, open_to_nigeria="no")
        with override_settings(SEARCH_PROVIDER="tavily", SEARCH_API_KEY="x"), mock.patch.object(remote_jobs.discovery, "search", return_value=self.leads()), \
                mock.patch.object(remote_jobs, "_read", return_value=posting):
            out = remote_jobs.discover(self.ctx(), self.profile, [])
        self.assertEqual(out["found"], [])
        self.assertFalse(Opportunity.objects.filter(kind="JOB").exists())

    def test_jobs_and_placements_do_not_mix_and_job_email_is_not_about_siwes(self):
        from apps.opportunities import matching, remote_jobs
        from apps.opportunities.models import Opportunity
        posting = remote_jobs.JobPosting(is_job_posting=True, company="Acme", role="Backend Engineer", remote=True, open_to_nigeria="yes", requirements="Python")
        with override_settings(SEARCH_PROVIDER="tavily", SEARCH_API_KEY="x"), mock.patch.object(remote_jobs.discovery, "search", return_value=self.leads()[:1]), \
                mock.patch.object(remote_jobs, "_read", return_value=posting):
            remote_jobs.discover(self.ctx(), self.profile, [])
        job = Opportunity.objects.get(kind="JOB")
        match = matching.evaluate(matching.StudentSnapshot.of(self.profile), job)
        self.assertTrue(match.eligible)
        self.assertGreater(match.score, 50)
        facts = documents.build_facts(self.profile)
        email = documents.template_email(facts, job)
        self.assertIn("Backend Engineer role at Acme", email)
        self.assertNotIn("SIWES", email)
        self.assertEqual(documents.subject_for(facts, job), "Application for Backend Engineer: " + facts["full_name"])
        self.profile.preference.placement_type = "SIWES"  # a student can look for both: the job still scores as a job
        self.profile.preference.save()
        self.assertTrue(matching.evaluate(matching.StudentSnapshot.of(self.profile), job).eligible)
        self.assertIn("Backend Engineer role at Acme", documents.template_email(documents.build_facts(self.profile), job))


class AssistantModeTests(PlacementBase):
    def test_writing_remote_job_switches_to_a_job_search_even_on_the_placement_setting(self):
        from apps.applications import workflows
        for text, job in (("I need a remote Django developer job", True), ("remote job", True), ("Find me remote work from home roles", True),
                          ("6-month SIWES in Ibadan", False), ("remote internship", False), ("", False)):
            self.assertEqual(workflows.wants_job(text), job, text)
        profile = self.user.student_profile
        ctx = mock.Mock(input={"mode": "SIWES", "request_text": "remote backend developer job"}, task=mock.Mock(user=self.user))
        with mock.patch.object(workflows, "_profile_of", return_value=profile), mock.patch.object(workflows.discovery, "parse_request", return_value={"states": [], "roles": ["backend developer"]}):
            self.assertEqual(workflows._check_profile(ctx)["placement_type"], "JOB")

    def test_mode_on_the_task_sets_what_is_searched(self):
        from apps.applications import workflows
        profile = self.user.student_profile
        ctx = mock.Mock(input={"mode": "JOB", "request_text": ""}, task=mock.Mock(user=self.user))
        ctx.task.user.student_profile = profile
        with mock.patch.object(workflows, "_profile_of", return_value=profile), mock.patch.object(workflows.discovery, "parse_request", return_value={"states": [], "roles": []}):
            out = workflows._check_profile(ctx)
            self.assertEqual(out["placement_type"], "JOB")
            profile.preference.refresh_from_db()
            self.assertEqual(profile.preference.placement_type, "JOB")
            ctx.input = {"mode": "SIWES"}
            out = workflows._check_profile(ctx)
        self.assertEqual(out["placement_type"], "SIWES")
        self.assertTrue(out["states"])


class JobScopeTests(RemoteJobTests):
    def test_scope_separates_jobs_from_placements(self):
        from apps.opportunities import remote_jobs
        posting = remote_jobs.JobPosting(is_job_posting=True, company="Acme", role="Backend Engineer", remote=True, open_to_nigeria="yes", requirements="Python")
        with override_settings(SEARCH_PROVIDER="tavily", SEARCH_API_KEY="x"), mock.patch.object(remote_jobs.discovery, "search", return_value=self.leads()[:1]), \
                mock.patch.object(remote_jobs, "_read", return_value=posting):
            remote_jobs.discover(self.ctx(), self.profile, [])
        jobs = self.api.get("/api/v1/opportunities/?scope=jobs").json()
        places = self.api.get("/api/v1/opportunities/?scope=placements").json()
        titles = lambda r: [o["title"] for o in (r["results"] if isinstance(r, dict) else r)]
        self.assertEqual(titles(jobs), ["Backend Engineer"])
        self.assertNotIn("Backend Engineer", titles(places))
        self.assertTrue(all(m["kind"] == "JOB" for m in self.api.get("/api/v1/matches/?all=true&scope=jobs").json()["results"]))
        self.assertTrue(all(m["kind"] != "JOB" for m in self.api.get("/api/v1/matches/?all=true&scope=placements").json()["results"]))
