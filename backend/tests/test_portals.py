import csv
import io
from datetime import date

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.accounts.models import Consent, Role, User
from apps.agents import engine
from apps.agents.models import AgentAction, AgentApproval, AgentTask, TaskStatus
from apps.applications.models import Application
from apps.audit.models import AuditLog
from apps.integrations.models import EmailAccount
from apps.students.models import LogbookEntry, StudentDocument
from apps.universities.models import University, UniversityAdminProfile

from .base import BaseTest
from .test_employers import APPLICANTS, EmployerBase

PDF = b"%PDF-1.4 acceptance letter"


class PlacedStudentBase(EmployerBase):
    """A student with an accepted offer from a verified employer."""

    def setUp(self):
        super().setUp()
        self.employer_user, self.hr, self.posting_id = self.verified_employer_with_posting()
        self.application, _ = self.apply()
        self.hr.post(f"{APPLICANTS}{self.application.pk}/offer/", {"start_date": "2027-03-01"}, format="json")
        self.api.post(f"/api/v1/applications/{self.application.pk}/offer/accept/")
        self.university = self.user.student_profile.university

    def university_admin(self, university=None, email="siwes@unimed.edu.ng"):
        user = self.make_user(email, Role.UNIVERSITY_ADMIN)
        UniversityAdminProfile.objects.create(user=user, university=university or self.university)
        return self.client_for(user)

    def upload_letter(self):
        return self.api.post("/api/v1/documents/", {"kind": "ACCEPTANCE_LETTER", "file": SimpleUploadedFile("letter.pdf", PDF)}, format="multipart")


class UniversityPortalTests(PlacedStudentBase):
    def test_overview_students_and_export(self):
        self.onboard("searching@example.com")  # same institution, no placement
        portal = self.university_admin()
        overview = portal.get("/api/v1/university/overview/").data
        self.assertEqual((overview["students"], overview["by_state"]["PLACED"], overview["placed_unverified"]), (2, 1, 1))
        rows = portal.get("/api/v1/university/students/").data["results"]
        placed = next(r for r in rows if r["placement"]["state"] == "PLACED")
        self.assertEqual((placed["full_name"], placed["placement"]["company"]), ("Ada Obi", "Paystackish Ltd"))
        self.assertEqual(set(placed), {"id", "full_name", "matric_number", "department", "course", "level", "placement"})  # no email, CV or messages
        self.assertEqual(portal.get("/api/v1/university/students/?placed=false").data["count"], 1)
        self.assertEqual(portal.get("/api/v1/university/students/?search=zzz").data["count"], 0)
        self.assertEqual(portal.get("/api/v1/university/students/?state=not_started").data["count"], 1)
        export = portal.get("/api/v1/university/export.csv")
        table = list(csv.reader(io.StringIO(export.content.decode())))
        self.assertEqual((export["Content-Type"], len(table)), ("text/csv", 3))
        self.assertIn("Paystackish Ltd", [cell for row in table for cell in row])

    def test_verify_placement_needs_the_acceptance_letter(self):
        portal = self.university_admin()
        offer_id = portal.get("/api/v1/university/students/?state=placed").data["results"][0]["placement"]["offer_id"]
        self.assertEqual(portal.post(f"/api/v1/university/placements/{offer_id}/verify/").status_code, 409)
        self.assertEqual(self.upload_letter().status_code, 201)
        student_id = self.user.student_profile.pk
        letter = portal.get(f"/api/v1/university/students/{student_id}/acceptance-letter/")
        self.assertEqual(b"".join(letter.streaming_content), PDF)
        verified = portal.post(f"/api/v1/university/placements/{offer_id}/verify/")
        self.assertIsNotNone(verified.data["verified_at"])
        workspace = self.api.get("/api/v1/siwes/").data
        self.assertEqual([c["done"] for c in workspace["checklist"]], [False, True, True, True, False])

    def test_institutions_are_walled_off_from_each_other(self):
        self.upload_letter()
        other = self.university_admin(University.objects.create(name="Other University"), "siwes@other.edu.ng")
        self.assertEqual(other.get("/api/v1/university/overview/").data["students"], 0)
        self.assertEqual(other.get("/api/v1/university/students/").data["count"], 0)
        offer_id = self.application.offer.pk
        self.assertEqual(other.post(f"/api/v1/university/placements/{offer_id}/verify/").status_code, 404)
        self.assertEqual(other.get(f"/api/v1/university/students/{self.user.student_profile.pk}/acceptance-letter/").status_code, 404)
        for outsider in (self.api, self.hr):  # students and employers have no portal access at all
            self.assertEqual(outsider.get("/api/v1/university/students/").status_code, 403)
        # A university cannot open anything except the acceptance letter.
        cv = StudentDocument.objects.get(kind="CV", student=self.user.student_profile)
        mine = self.university_admin(email="second@unimed.edu.ng")
        self.assertEqual(mine.get(f"/api/v1/documents/{cv.pk}/download/").status_code, 403)


class SiwesWorkspaceTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.api = self.client_for(self.user)

    def add(self, **fields):
        entry = {"week": 1, "date": "2027-03-02", "activities": "Set up the Django project. Wrote my first API endpoint.",
                 "skills_learned": "Django REST Framework, Git branching", **fields}
        return self.api.post("/api/v1/siwes/logbook/", entry, format="json")

    def test_everything_is_built_from_the_students_own_entries(self):
        empty = self.api.get("/api/v1/siwes/defence-questions/").data
        self.assertEqual(empty["from_your_logbook"], [])
        self.assertTrue(empty["general"])
        self.assertEqual(self.add().status_code, 201)
        self.add(week=2, date="2027-03-09", activities="Fixed a login bug.", skills_learned="git branching; Debugging", challenges="Slow internet")
        workspace = self.api.get("/api/v1/siwes/").data
        self.assertEqual((workspace["logbook"]["entries"], [w["week"] for w in workspace["logbook"]["weeks"]]), (2, [1, 2]))
        report = {c["title"]: c["your_material"] for c in self.api.get("/api/v1/siwes/report-outline/").data["chapters"]}
        self.assertEqual(len(report["Chapter 3: Work carried out"]["from_your_logbook"]), 2)
        self.assertEqual(report["Chapter 4: Skills and experience gained"]["skills_you_recorded"], ["Django REST Framework", "Git branching", "Debugging"])
        self.assertEqual(report["Chapter 2: The organisation"], {"company": None})  # no placement: nothing is assumed
        questions = self.api.get("/api/v1/siwes/defence-questions/").data["from_your_logbook"]
        self.assertIn("Django REST Framework", questions[0]["question"])
        self.assertTrue(any("Set up the Django project" in q["question"] for q in questions))

    def test_logbook_is_private_and_validated(self):
        entry = self.add().data
        self.assertEqual(self.add(week=0).status_code, 400)
        other = self.client_for(self.make_user("bola@example.com"))
        self.assertEqual(other.get("/api/v1/siwes/logbook/").data, [])
        self.assertEqual(other.patch(f"/api/v1/siwes/logbook/{entry['id']}/", {"activities": "x"}, format="json").status_code, 404)
        self.assertEqual(self.api.delete(f"/api/v1/siwes/logbook/{entry['id']}/").status_code, 204)
        employer = self.client_for(self.make_user("hr@x.com", Role.EMPLOYER))
        self.assertEqual(employer.get("/api/v1/siwes/").status_code, 403)


class AdminConsoleTests(PlacedStudentBase):
    def setUp(self):
        super().setUp()
        self.admin_user = self.make_user("admin@example.com", Role.PLATFORM_ADMIN)
        self.admin = self.client_for(self.admin_user)

    def test_overview_counts_real_things(self):
        data = self.admin.get("/api/v1/admin/overview/").data
        self.assertEqual((data["people"]["students"], data["people"]["employers"]), (1, 1))
        self.assertEqual((data["applications"]["submitted"], data["applications"]["placements"], data["applications"]["by_channel"]), (1, 1, {"PLATFORM": 1}))
        self.assertEqual(data["opportunities"]["open_confirmed"], 1)
        self.assertEqual((data["agent_tasks"]["failed"], data["ai"]["configured"]), (0, False))
        for client in (self.api, self.hr):
            for path in ("overview/", "tasks/", "audit-log/", "university-admins/", "institutions/"):
                self.assertEqual(client.get(f"/api/v1/admin/{path}").status_code, 403)

    def test_failed_task_can_be_inspected_and_safely_retried(self):
        task = engine.create_task(self.user, "applications.submit", {"application_id": "00000000-0000-0000-0000-000000000000"})
        self.assertEqual(engine.run_task(task.pk), TaskStatus.FAILED)
        listed = self.admin.get("/api/v1/admin/tasks/?status=failed").data["results"]
        self.assertEqual([t["id"] for t in listed], [str(task.pk)])
        detail = self.admin.get(f"/api/v1/admin/tasks/{task.pk}/").data
        self.assertEqual(detail["user_email"], "ada@example.com")
        self.assertNotIn("input", detail)  # admins see what failed, not the student's content
        self.assertTrue(AuditLog.objects.filter(action="admin.task.view", actor=self.admin_user, target_id=str(task.pk)).exists())
        retried = self.admin.post(f"/api/v1/admin/tasks/{task.pk}/retry/")
        self.assertEqual(retried.data["status"], "QUEUED")
        self.assertEqual(self.admin.post(f"/api/v1/admin/tasks/{task.pk}/retry/").status_code, 409)  # not failed any more

    def test_retry_is_refused_when_an_action_may_already_have_happened(self):
        task = AgentTask.objects.create(user=self.user, workflow="applications.submit", status="FAILED")
        AgentAction.objects.create(task=task, kind="email.send", idempotency_key="k", status="STARTED")
        res = self.admin.post(f"/api/v1/admin/tasks/{task.pk}/retry/")
        self.assertEqual(res.status_code, 409)
        self.assertIn("unknown outcome", res.data["error"]["message"])

    def test_creating_a_university_admin_and_verifying_an_institution(self):
        new = self.user.student_profile.university
        new.is_verified = False
        new.save()
        self.assertEqual(self.admin.get("/api/v1/admin/institutions/").data["count"], 1)
        mail.outbox.clear()
        res = self.admin.post("/api/v1/admin/university-admins/", {"email": "Coordinator@unimed.edu.ng", "full_name": "Dr Coordinator", "university": str(new.pk)}, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        user = User.objects.get(email="coordinator@unimed.edu.ng")
        self.assertEqual((user.role, user.has_usable_password()), (Role.UNIVERSITY_ADMIN, False))
        self.assertIn("/reset-password?uid=", mail.outbox[0].body)  # they choose their own password
        self.assertEqual(self.admin.get("/api/v1/admin/institutions/").data["count"], 0)
        self.assertEqual(self.client_for(user).get("/api/v1/university/overview/").data["students"], 1)
        self.assertEqual(self.admin.post("/api/v1/admin/university-admins/", {"email": "ada@example.com", "full_name": "x", "university": str(new.pk)}, format="json").status_code, 400)


class PrivacyTests(PlacedStudentBase):
    def test_registration_records_consent_and_requires_it(self):
        from rest_framework.test import APIClient
        payload = {"email": "new@example.com", "password": "correct-horse-battery", "full_name": "New Person"}
        self.assertEqual(APIClient().post("/api/v1/auth/register/", {**payload, "accept_terms": False}, format="json").status_code, 400)
        self.assertEqual(APIClient().post("/api/v1/auth/register/", payload, format="json").status_code, 400)
        self.assertEqual(APIClient().post("/api/v1/auth/register/", {**payload, "accept_terms": True}, format="json").status_code, 201)
        consent = Consent.objects.get(user__email="new@example.com")
        self.assertEqual((consent.kind, bool(consent.version)), ("terms_and_privacy", True))

    def test_export_contains_the_persons_own_data_only(self):
        LogbookEntry.objects.create(student=self.user.student_profile, week=1, date=date(2027, 3, 2), activities="Did things")
        data = self.api.get("/api/v1/auth/me/export/").data
        self.assertEqual(data["account"]["email"], "ada@example.com")
        self.assertEqual(data["student_profile"]["applications"][0]["company"], "Paystackish Ltd")
        self.assertEqual(sorted(s["name"] for s in data["student_profile"]["skills"]), ["Django", "Python"])
        self.assertEqual(len(data["student_profile"]["logbook"]), 1)
        self.assertNotIn("hr@paystackish.com", str(data))
        self.assertNotIn("password", str(data).lower().replace("password reset", ""))

    def test_delete_account_erases_personal_data(self):
        import os
        EmailAccount.objects.create(user=self.user, provider="GMAIL", email_address="ada@gmail.com", status="CONNECTED")
        Consent.objects.create(user=self.user, kind="terms_and_privacy", version="2026-11")
        files = [d.file.path for d in StudentDocument.objects.filter(student=self.user.student_profile)]
        self.assertEqual(self.api.post("/api/v1/auth/me/delete/", {"password": "wrong"}, format="json").status_code, 400)
        from unittest import mock
        with mock.patch("apps.integrations.gmail.requests.post"):
            done = self.api.post("/api/v1/auth/me/delete/", {"password": "correct-horse-battery"}, format="json")
        self.assertEqual(done.status_code, 200, done.data)

        user = User.objects.get(pk=self.user.pk)
        self.assertEqual((user.is_active, user.full_name, user.phone, user.has_usable_password()), (False, "Deleted user", "", False))
        self.assertTrue(user.email.endswith("@deleted.invalid"))
        self.assertFalse(any(os.path.exists(f) for f in files))
        profile = user.student_profile
        self.assertEqual((profile.skills.count(), profile.experiences.count(), profile.course_of_study, profile.university), (0, 0, "", None))
        self.assertEqual((EmailAccount.objects.count(), user.notifications.count()), (0, 0))
        self.assertFalse(AgentApproval.objects.filter(user=user).exclude(payload={}).exists())
        application = Application.objects.get(pk=self.application.pk)
        self.assertEqual(application.status, "WITHDRAWN")
        self.assertFalse(application.documents.exclude(content="").exists())
        self.assertIsNotNone(user.consents.get().withdrawn_at)

        from rest_framework.test import APIClient
        login = APIClient().post("/api/v1/auth/login/", {"email": "ada@example.com", "password": "correct-horse-battery"}, format="json")
        self.assertEqual(login.status_code, 401)
        self.assertEqual(self.hr.get(APPLICANTS).data["count"], 0)  # the employer no longer sees the person
        self.assertEqual(self.university_admin().get("/api/v1/university/students/").data["count"], 0)
        self.assertEqual(APIClient().post("/api/v1/auth/register/", {"email": "ada@example.com", "password": "correct-horse-battery", "full_name": "Ada Again", "accept_terms": True}, format="json").status_code, 201)

    def test_employer_deletion_closes_their_postings(self):
        from apps.opportunities.models import Opportunity
        self.hr.post("/api/v1/auth/me/delete/", {"password": "correct-horse-battery"}, format="json")
        self.assertEqual(Opportunity.objects.get(pk=self.posting_id).status, "CLOSED")


class WebAppRouteTests(BaseTest):
    def test_non_api_paths_serve_the_app_and_api_paths_do_not(self):
        from rest_framework.test import APIClient
        client = APIClient()
        for path in ("/", "/login", "/app/applications/123", "/reset-password?uid=x&token=y"):
            self.assertEqual(client.get(path).status_code, 200, path)
        self.assertEqual(client.get("/api/v1/nope/").status_code, 404)
        self.assertEqual(client.get("/api/v1/health/").status_code, 200)
