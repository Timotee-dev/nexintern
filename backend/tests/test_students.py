import io
import re
import shutil
import tempfile

import docx
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.agents import engine
from apps.agents.models import AgentTask, TaskStatus
from apps.students.models import Skill, StudentDocument, StudentSkill
from apps.students.services import get_or_create_skill, skill_slug, skills_mentioned
from apps.universities.models import Department, University

from .base import BaseTest

ME = "/api/v1/students/me/"
DOCS = "/api/v1/documents/"
GOOD = {"email": "ada@example.com", "password": "correct-horse-battery", "full_name": "Ada Obi", "accept_terms": True}

CV_TEXT = [
    "Ada Obi - 300 level Computer Science, University of Medical Sciences, Ondo",
    "Skills: Python, Django, PostgreSQL, Git and C++. Some SQL.",
    "Built a voting platform with React. I like to go hiking and react quickly to feedback.",
]


def make_docx(lines=CV_TEXT) -> bytes:
    document, buffer = docx.Document(), io.BytesIO()
    for line in lines:
        document.add_paragraph(line)
    document.save(buffer)
    return buffer.getvalue()


def make_pdf(lines=CV_TEXT) -> bytes:
    text = "BT /F1 11 Tf 50 760 Td " + " ".join(f"({l}) Tj 0 -16 Td".replace("\\", "") for l in lines) + " ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text.encode()),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)
    return out


class AccountFlowTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.api = APIClient()

    def _link_params(self, message):
        return dict(re.findall(r"[?&](\w+)=([^&\s]+)", message.body))

    def test_email_verification(self):
        self.api.post("/api/v1/auth/register/", GOOD, format="json")
        self.assertEqual(len(mail.outbox), 1)
        token = self._link_params(mail.outbox[0])["token"]
        bad = self.api.post("/api/v1/auth/verify-email/confirm/", {"token": token[:-3] + "abc"}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertIsNone(User.objects.get().email_verified_at)
        ok = self.api.post("/api/v1/auth/verify-email/confirm/", {"token": token}, format="json")
        self.assertEqual(ok.status_code, 200)
        self.assertIsNotNone(User.objects.get().email_verified_at)

    def test_password_reset(self):
        self.api.post("/api/v1/auth/register/", GOOD, format="json")
        mail.outbox.clear()
        unknown = self.api.post("/api/v1/auth/password-reset/request/", {"email": "nobody@example.com"}, format="json")
        known = self.api.post("/api/v1/auth/password-reset/request/", {"email": "ADA@example.com"}, format="json")
        self.assertEqual((unknown.status_code, unknown.data), (known.status_code, known.data))  # no account probing
        self.assertEqual(len(mail.outbox), 1)
        params = self._link_params(mail.outbox[0])
        confirm = "/api/v1/auth/password-reset/confirm/"
        weak = self.api.post(confirm, {**params, "new_password": "12345678"}, format="json")
        self.assertEqual(weak.status_code, 400)
        forged = self.api.post(confirm, {"uid": params["uid"], "token": "x-y", "new_password": "a-brand-new-passphrase"}, format="json")
        self.assertEqual(forged.status_code, 400)
        done = self.api.post(confirm, {**params, "new_password": "a-brand-new-passphrase"}, format="json")
        self.assertEqual(done.status_code, 200, done.data)
        login = lambda pw: self.api.post("/api/v1/auth/login/", {"email": GOOD["email"], "password": pw}, format="json").status_code  # noqa: E731
        self.assertEqual((login(GOOD["password"]), login("a-brand-new-passphrase")), (401, 200))
        again = self.api.post(confirm, {**params, "new_password": "yet-another-passphrase"}, format="json")
        self.assertEqual(again.status_code, 400)  # a reset link works once


class OnboardingTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.api = self.client_for(self.user)
        self.uni = University.objects.create(name="University of Medical Sciences, Ondo", short_name="UNIMED", state="Ondo")
        self.dept = Department.objects.create(university=self.uni, name="Computer Science")

    def test_profile_update_and_missing_list(self):
        start = self.api.get(ME)
        self.assertEqual(start.status_code, 200)
        self.assertIn("university", start.data["missing"])
        res = self.api.patch(ME, {
            "university": str(self.uni.pk), "department": str(self.dept.pk), "course_of_study": "Computer Science",
            "academic_level": "300", "state_of_residence": "Ondo",
            "preference": {"placement_type": "SIWES", "duration_months": 6, "expected_start_date": "2027-03-01",
                           "preferred_states": ["Lagos", "Ondo"], "preferred_industries": ["Software engineering"]},
        }, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["university_name"], self.uni.name)
        self.assertEqual(res.data["preference"]["preferred_states"], ["Lagos", "Ondo"])
        self.assertEqual(res.data["missing"], ["skills"])  # a CV is not required: one is built from the profile
        self.assertEqual(self.api.post(f"{ME}complete-onboarding/").status_code, 400)

    def test_department_must_belong_to_university(self):
        other = Department.objects.create(university=University.objects.create(name="Other U"), name="Law")
        res = self.api.patch(ME, {"university": str(self.uni.pk), "department": str(other.pk)}, format="json")
        self.assertEqual(res.status_code, 400)
        self.api.patch(ME, {"university": str(self.uni.pk), "department": str(self.dept.pk)}, format="json")
        moved = self.api.patch(ME, {"university": str(other.university.pk)}, format="json")
        self.assertIsNone(moved.data["department"])  # stale department is cleared, not kept

    def test_only_students_have_a_student_profile(self):
        employer = self.client_for(self.make_user("boss@example.com", Role.EMPLOYER))
        self.assertEqual(employer.get(ME).status_code, 403)
        self.assertEqual(employer.post(DOCS).status_code, 403)
        self.assertEqual(APIClient().get(ME).status_code, 401)

    def test_skills(self):
        self.assertNotEqual(skill_slug("C++"), skill_slug("C"))
        self.assertNotEqual(skill_slug("C#"), skill_slug("C"))
        url = f"{ME}skills/"
        for name in ("Python", "C++", "python "):
            self.assertEqual(self.api.post(url, {"name": name, "level": "intermediate"}, format="json").status_code, 201)
        rows = self.api.get(url).data
        self.assertEqual([r["name"] for r in rows], ["C++", "Python"])  # "python " did not create a duplicate
        self.assertEqual(self.api.delete(f"{url}{rows[0]['id']}/").status_code, 204)
        other = self.client_for(self.make_user("bola@example.com"))
        self.assertEqual(other.get(url).data, [])
        self.assertEqual(other.delete(f"{url}{rows[1]['id']}/").status_code, 404)

    def test_experiences_are_private_and_validated(self):
        url = f"{ME}experiences/"
        made = self.api.post(url, {"kind": "PROJECT", "title": "Voting platform", "description": "Django + React"}, format="json")
        self.assertEqual(made.status_code, 201, made.data)
        bad = self.api.post(url, {"kind": "EXPERIENCE", "title": "x", "start_date": "2026-05-01", "end_date": "2026-01-01"}, format="json")
        self.assertEqual(bad.status_code, 400)
        other = self.client_for(self.make_user("bola@example.com"))
        self.assertEqual(other.get(url).data, [])
        self.assertEqual(other.patch(f"{url}{made.data['id']}/", {"title": "hacked"}, format="json").status_code, 404)

    def test_university_lookup_and_suggestion(self):
        found = self.api.get("/api/v1/universities/?search=unimed")
        self.assertEqual(found.data["count"], 1)
        dup = self.api.post("/api/v1/universities/", {"name": "university of medical sciences,  ondo"}, format="json")
        self.assertEqual((dup.status_code, dup.data["id"]), (200, str(self.uni.pk)))
        new = self.api.post("/api/v1/universities/", {"name": "Wesley University, Ondo", "state": "Ondo"}, format="json")
        self.assertEqual((new.status_code, new.data["is_verified"]), (201, False))
        deps = f"/api/v1/universities/{self.uni.pk}/departments/"
        self.assertEqual(self.api.post(deps, {"name": "computer science"}, format="json").status_code, 200)
        self.assertEqual(self.api.post(deps, {"name": "Nursing"}, format="json").status_code, 201)
        self.assertEqual(len(self.api.get(deps).data), 2)

    def test_seed_is_idempotent(self):
        call_command("seed_reference_data", verbosity=0, stdout=io.StringIO())
        counts = (University.objects.count(), Skill.objects.count())
        call_command("seed_reference_data", verbosity=0, stdout=io.StringIO())
        self.assertEqual(counts, (University.objects.count(), Skill.objects.count()))
        self.assertTrue(University.objects.filter(short_name="UNIMED").count() == 1)


class DocumentTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        self.user = self.make_user()
        self.api = self.client_for(self.user)
        for name in ("Python", "Django", "PostgreSQL", "Git", "C++", "C", "SQL", "React", "Golang", "Rust"):
            get_or_create_skill(name)

    def upload(self, content=None, name="cv.docx", kind="CV", client=None):
        file = SimpleUploadedFile(name, make_docx() if content is None else content)
        return (client or self.api).post(DOCS, {"kind": kind, "file": file}, format="multipart")

    def test_cv_upload_is_read_in_the_background_and_skills_need_confirmation(self):
        confirmed = StudentSkill.objects.create(student=self.user.student_profile, skill=Skill.objects.get(name="Python"), level="advanced")
        res = self.upload()
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["extraction_status"], "PENDING")
        task = AgentTask.objects.get(pk=res.data["extraction_task"])
        self.assertEqual(task.status, TaskStatus.QUEUED)  # the upload request did not do the reading itself

        self.assertEqual(engine.run_task(task.pk), TaskStatus.COMPLETED)
        task.refresh_from_db()
        # Literal matches only: "C" alone and lower-case "react"/"go" as ordinary words are not skills.
        self.assertEqual(sorted(task.result["suggested_skills"]), ["C++", "Django", "Git", "PostgreSQL", "React", "SQL"])
        rows = {r["name"]: r for r in self.api.get(f"{ME}skills/").data}
        self.assertEqual((rows["Django"]["confirmed"], rows["Django"]["source"]), (False, "CV_EXTRACTED"))
        confirmed.refresh_from_db()
        self.assertEqual((confirmed.confirmed, confirmed.level), (True, "advanced"))  # existing entry untouched
        self.assertNotIn("Golang", rows)  # nothing invented

        self.assertTrue(self.api.post(f"{ME}skills/{rows['Django']['id']}/confirm/").data["confirmed"])
        text = self.api.get(f"{DOCS}{res.data['id']}/text/")
        self.assertIn("voting platform", text.data["text"])

    def test_pdf_cv(self):
        res = self.upload(make_pdf(), "My CV.pdf")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(engine.run_task(res.data["extraction_task"]), TaskStatus.COMPLETED)
        self.assertIn("Django", AgentTask.objects.get(pk=res.data["extraction_task"]).result["suggested_skills"])

    def test_unreadable_cv_fails_cleanly(self):
        res = self.upload(make_pdf(lines=[]), "scan.pdf")
        self.assertEqual(engine.run_task(res.data["extraction_task"]), TaskStatus.FAILED)
        self.assertEqual(StudentDocument.objects.get().extraction_status, "FAILED")
        self.assertIn("No readable text", AgentTask.objects.get().last_error)
        self.assertEqual(self.api.get(f"{DOCS}{res.data['id']}/text/").status_code, 409)
        self.assertEqual(StudentSkill.objects.count(), 0)

    def test_upload_validation(self):
        cases = {
            "executable": self.upload(b"MZ\x90\x00binary", "cv.exe"),
            "disguised": self.upload(b"MZ\x90\x00 not really a pdf", "cv.pdf"),
            "empty": self.upload(b"", "cv.pdf"),
            "image as CV": self.upload(b"\x89PNG\r\n\x1a\n" + b"0" * 64, "cv.png"),
            "no extension": self.upload(make_docx(), "cv"),
        }
        for label, res in cases.items():
            self.assertEqual(res.status_code, 400, label)
        with override_settings(UPLOAD_MAX_BYTES=1000):
            self.assertEqual(self.upload().status_code, 400)
        self.assertEqual(StudentDocument.objects.count(), 0)
        ok = self.upload(b"\x89PNG\r\n\x1a\n" + b"0" * 64, "id card.png", kind="STUDENT_ID")
        self.assertEqual((ok.status_code, ok.data["extraction_task"]), (201, None))

    def test_filenames_are_never_trusted(self):
        res = self.upload(name="../../etc/passwd\\evil<script>.docx")
        document = StudentDocument.objects.get()
        self.assertRegex(document.file.name, r"^student-documents/\d{4}/\d{2}/[0-9a-f]{32}\.docx$")
        self.assertNotIn("/", res.data["original_name"])
        self.assertNotIn("<", res.data["original_name"])

    def test_duplicate_upload_is_not_stored_twice(self):
        content = make_docx()  # built once: a .docx embeds a timestamp, so two builds a second apart are different files
        first, second = self.upload(content), self.upload(content)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.data["id"], second.data["id"])
        self.assertEqual((StudentDocument.objects.count(), AgentTask.objects.count()), (1, 1))

    def test_documents_are_private(self):
        res = self.upload()
        path = f"{DOCS}{res.data['id']}/"
        mine = self.api.get(f"{path}download/")
        self.assertEqual(mine.status_code, 200)
        self.assertTrue(b"".join(mine.streaming_content).startswith(b"PK"))
        self.assertIn("attachment", mine["Content-Disposition"])
        other = self.client_for(self.make_user("bola@example.com"))
        for response in (other.get(path), other.get(f"{path}download/"), other.get(f"{path}text/"), other.delete(path)):
            self.assertEqual(response.status_code, 404)
        self.assertEqual(other.get(DOCS).data["count"], 0)
        self.assertEqual(APIClient().get(f"{path}download/").status_code, 401)
        # The extraction task cannot be pointed at someone else's document either.
        stolen = engine.create_task(other.handler._force_user, "documents.extract_cv", {"document_id": res.data["id"]})
        self.assertEqual(engine.run_task(stolen.pk), TaskStatus.FAILED)

    def test_delete_removes_the_file(self):
        res = self.upload()
        document = StudentDocument.objects.get()
        stored = document.file.path
        self.assertEqual(self.api.delete(f"{DOCS}{res.data['id']}/").status_code, 204)
        import os
        self.assertFalse(os.path.exists(stored))
        self.assertEqual(self.api.get(f"{DOCS}{res.data['id']}/").status_code, 404)
        self.assertEqual(self.api.get(DOCS).data["count"], 0)
        self.assertEqual(engine.run_task(res.data["extraction_task"]), TaskStatus.FAILED)  # nothing left to read

    def test_onboarding_completes_once_everything_is_present(self):
        uni = University.objects.create(name="UNIMED")
        self.api.patch(ME, {"university": str(uni.pk), "course_of_study": "Computer Science", "academic_level": "300",
                            "state_of_residence": "Ondo", "preference": {"duration_months": 6, "expected_start_date": "2027-03-01",
                                                                           "preferred_states": ["Lagos"]}}, format="json")
        self.upload()
        self.api.post(f"{ME}skills/", {"name": "Python"}, format="json")
        done = self.api.post(f"{ME}complete-onboarding/")
        self.assertEqual(done.status_code, 200, done.data)
        self.assertIsNotNone(done.data["onboarding_completed_at"])


class SkillMatchingTests(BaseTest):
    def test_literal_matching_rules(self):
        vocab = [get_or_create_skill(n) for n in ("C", "C++", "C#", "Go", "SQL", "Node.js", ".NET", "Java", "JavaScript")]
        found = lambda text: sorted(s.name for s in skills_mentioned(text, vocab))  # noqa: E731
        self.assertEqual(found("I write C++ and JavaScript, plus node.js services"), ["C++", "JavaScript", "Node.js"])
        self.assertEqual(found("Experienced in C# and .NET; MySQL not sql"), [".NET", "C#"])
        self.assertEqual(found("I go to school"), [])
        self.assertEqual(found("Languages: Go, SQL"), ["Go", "SQL"])
