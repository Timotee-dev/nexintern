from datetime import timedelta
from unittest import mock

from django.utils import timezone

from apps.accounts.models import Role
from apps.agents.models import AgentApproval, AgentTask
from apps.applications.models import Application, ApplicationSubmission
from apps.applications.models import ApplicationStatus as S
from apps.companies.models import Company
from apps.employers.models import EmployerProfile
from apps.integrations import gmail
from apps.notifications.models import Notification
from apps.opportunities.models import Opportunity

from .base import PlacementBase

ORG = "/api/v1/employers/organization/"
OPPS = "/api/v1/employers/opportunities/"
APPLICANTS = "/api/v1/employers/applicants/"
POSTING = {
    "title": "SIWES Software Engineering Intern", "kind": "SIWES", "description": "Work with our Django team.",
    "eligible_courses": ["Computer Science", "Software Engineering"], "duration_months_min": 3, "duration_months_max": 6,
    "locations": [{"state": "Lagos", "city": "Yaba"}], "skills": [{"name": "Python", "required": True}, {"name": "Docker"}],
}


class EmployerBase(PlacementBase):
    def employer(self, email="hr@paystackish.com", verified_email=True):
        user = self.make_user(email, Role.EMPLOYER)
        if verified_email:
            user.email_verified_at = timezone.now()
            user.save()
        return user, self.client_for(user)

    def verified_employer_with_posting(self):
        user, api = self.employer()
        api.post(ORG, {"name": "Paystackish Ltd", "website": "https://paystackish.com", "industry": "Technology", "state": "Lagos"}, format="json")
        posting = api.post(OPPS, POSTING, format="json")
        assert posting.status_code == 201, posting.data
        assert api.post(f"{OPPS}{posting.data['id']}/publish/").status_code == 200
        return user, api, posting.data["id"]

    def apply(self):
        """The student's agent finds the posting, the student approves, and it is delivered on the platform."""
        self.find()
        approval = AgentApproval.objects.get(status="PENDING", user=self.user)
        self.decide(approval)
        return Application.objects.get(student=self.user.student_profile), approval


class OrganizationTests(EmployerBase):
    def test_work_email_on_the_company_domain_verifies_automatically(self):
        _, api = self.employer()
        res = api.post(ORG, {"name": "Paystackish Ltd", "website": "https://www.paystackish.com", "state": "Lagos"}, format="json")
        self.assertEqual((res.status_code, res.data["verified"]), (201, True))
        company = Company.objects.get()
        self.assertEqual((company.verification_status, company.origin), ("EMPLOYER_VERIFIED", "EMPLOYER_REGISTERED"))
        self.assertEqual(company.verifications.get().method, "work_email_domain")
        self.assertEqual(api.post(ORG, {"name": "Another"}, format="json").status_code, 409)  # one organization per account

    def test_anything_else_waits_for_an_admin(self):
        cases = {"free mailbox": self.employer("someone@gmail.com"), "unverified address": self.employer("boss@paystackish.com", verified_email=False)}
        for label, (user, api) in cases.items():
            name = f"Company {label}"
            res = api.post(ORG, {"name": name, "website": f"https://{'paystackish.com' if 'unverified' in label else 'othersite.ng'}"}, format="json")
            self.assertEqual((res.status_code, res.data["verified"]), (201, False), label)
            draft = api.post(OPPS, POSTING, format="json")
            self.assertEqual((draft.status_code, draft.data["status"]), (201, "DRAFT"))  # may prepare...
            self.assertEqual(api.post(f"{OPPS}{draft.data['id']}/publish/").status_code, 403)  # ...but not publish
            self.assertEqual(api.get(APPLICANTS).status_code, 403)
        self.assertEqual(Opportunity.objects.filter(status="OPEN").count(), 0)

        admin = self.client_for(self.make_user("admin@example.com", Role.PLATFORM_ADMIN))
        pending = admin.get("/api/v1/admin/employers/").data["results"]
        self.assertEqual(len(pending), 2)
        self.assertEqual(cases["free mailbox"][1].post(f"/api/v1/admin/employers/{pending[0]['id']}/verify/").status_code, 403)
        self.assertEqual(admin.post(f"/api/v1/admin/employers/{pending[0]['id']}/verify/", {"note": "CAC documents checked"}, format="json").status_code, 200)
        profile = EmployerProfile.objects.get(pk=pending[0]["id"])
        self.assertIsNotNone(profile.verified_at)
        self.assertEqual(profile.company.verifications.get().method, "admin_review")

    def test_an_organization_cannot_be_taken_over(self):
        self.verified_employer_with_posting()
        _, intruder = self.employer("ceo@paystackish.com")
        res = intruder.post(ORG, {"name": "PAYSTACKISH LIMITED", "website": "https://paystackish.com"}, format="json")
        self.assertEqual(res.status_code, 409)
        self.assertEqual(Company.objects.count(), 1)

    def test_students_have_no_employer_access(self):
        for response in (self.api.get(ORG), self.api.post(OPPS, POSTING, format="json"), self.api.get(APPLICANTS), self.api.get("/api/v1/admin/employers/")):
            self.assertEqual(response.status_code, 403)


class PostingTests(EmployerBase):
    def test_posting_lifecycle(self):
        _, api, posting_id = self.verified_employer_with_posting()
        posting = Opportunity.objects.get(pk=posting_id)
        self.assertEqual((posting.status, posting.evidence_level, posting.application_method), ("OPEN", "CONFIRMED_SIWES", "PLATFORM"))
        listed = self.api.get("/api/v1/opportunities/?siwes=true&state=lagos").data["results"]
        self.assertEqual([o["title"] for o in listed], [POSTING["title"]])
        self.assertEqual(listed[0]["skills"], [{"name": "Docker", "required": False}, {"name": "Python", "required": True}])

        edit = api.patch(f"{OPPS}{posting_id}/", {"locations": [{"state": "Ondo"}], "duration_months_max": 12}, format="json")
        self.assertEqual((edit.status_code, edit.data["locations"]), (200, [{"state": "Ondo", "city": ""}]))
        self.assertEqual(api.patch(f"{OPPS}{posting_id}/", {"duration_months_max": 1}, format="json").status_code, 400)
        self.assertEqual(api.delete(f"{OPPS}{posting_id}/").status_code, 409)  # published: close it instead
        self.assertEqual(api.post(f"{OPPS}{posting_id}/close/").data["status"], "CLOSED")
        self.assertEqual(self.api.get("/api/v1/opportunities/").data["count"], 0)

    def test_employers_cannot_touch_each_others_postings(self):
        _, _, posting_id = self.verified_employer_with_posting()
        _, rival = self.employer("hr@rival.ng")
        rival.post(ORG, {"name": "Rival Ltd", "website": "https://rival.ng"}, format="json")
        self.assertEqual(rival.get(OPPS).data["count"], 0)
        for response in (rival.get(f"{OPPS}{posting_id}/"), rival.patch(f"{OPPS}{posting_id}/", {"title": "x"}, format="json"),
                         rival.post(f"{OPPS}{posting_id}/close/")):
            self.assertEqual(response.status_code, 404)


class RecruitmentFlowTests(EmployerBase):
    def setUp(self):
        super().setUp()
        self.employer_user, self.hr, self.posting_id = self.verified_employer_with_posting()

    def test_application_is_delivered_on_the_platform_with_evidence(self):
        with mock.patch.object(gmail.requests, "post") as google:
            application, approval = self.apply()
        google.assert_not_called()  # an on-platform application involves no email at all
        self.assertEqual(approval.payload["channel"], "PLATFORM")
        self.assertEqual(application.status, S.SUBMITTED)
        self.assertGreater(float(application.match_score), 80)  # confirmed SIWES, right course, right state, has Python
        submission = ApplicationSubmission.objects.get()
        self.assertEqual((submission.channel, submission.status, submission.evidence["basis"]), ("PLATFORM", "CONFIRMED", "delivered_to_employer_portal"))
        self.assertTrue(Notification.objects.filter(user=self.employer_user, kind="NEW_APPLICANT").exists())
        self.assertEqual(self.hr.get(f"{OPPS}{self.posting_id}/").data["applicants"], 1)

    def test_employer_sees_only_delivered_applications_and_only_what_was_shared(self):
        self.find()  # prepared and awaiting the student's approval: not the employer's business yet
        self.assertEqual(self.hr.get(APPLICANTS).data["count"], 0)
        self.decide(AgentApproval.objects.get(status="PENDING"))
        application = Application.objects.get()
        row = self.hr.get(APPLICANTS).data["results"][0]
        self.assertEqual(row["applicant"], {"full_name": "Ada Obi", "institution": "University of Medical Sciences, Ondo", "course": "Computer Science", "level": "300"})
        detail = self.hr.get(f"{APPLICANTS}{application.pk}/").data
        self.assertEqual((detail["applicant"]["email"], detail["applicant"]["skills"]), ("ada@example.com", ["Django", "Python"]))
        self.assertIn("Ada Obi", detail["message"]["body"])
        self.assertEqual([f["kind"] for f in detail["files"]], ["CV"])

        cv = self.hr.get(f"{APPLICANTS}{application.pk}/files/{detail['files'][0]['document_id']}/")
        self.assertEqual(cv.status_code, 200)
        self.assertTrue(b"".join(cv.streaming_content).startswith(b"PK"))  # the CV the student uploaded
        self.assertEqual(self.hr.get(f"{APPLICANTS}{application.pk}/cover-letter/").status_code, 200)
        # A file the student did not send with this application is out of reach, even though it is the same student's.
        from django.core.files.uploadedfile import SimpleUploadedFile
        other = self.api.post("/api/v1/documents/", {"kind": "TRANSCRIPT", "file": SimpleUploadedFile("t.pdf", b"%PDF-1.4 transcript")}, format="multipart")
        self.assertEqual(self.hr.get(f"{APPLICANTS}{application.pk}/files/{other.data['id']}/").status_code, 404)

        _, rival = self.employer("hr@rival.ng")
        rival.post(ORG, {"name": "Rival Ltd", "website": "https://rival.ng"}, format="json")
        self.assertEqual(rival.get(APPLICANTS).data["count"], 0)
        for path in ("", "review/", "cover-letter/", f"files/{detail['files'][0]['document_id']}/"):
            method = rival.post if path == "review/" else rival.get
            self.assertEqual(method(f"{APPLICANTS}{application.pk}/{path}").status_code, 404)

    def test_review_interview_offer_accept(self):
        application, _ = self.apply()
        base = f"{APPLICANTS}{application.pk}/"
        self.assertEqual(self.hr.post(f"{base}review/").data["status"], S.UNDER_REVIEW)
        past = self.hr.post(f"{base}invite-to-interview/", {"scheduled_at": (timezone.now() - timedelta(days=1)).isoformat()}, format="json")
        self.assertEqual(past.status_code, 400)
        when = (timezone.now() + timedelta(days=5)).isoformat()
        invited = self.hr.post(f"{base}invite-to-interview/", {"scheduled_at": when, "mode": "video", "location": "Google Meet"}, format="json")
        self.assertEqual((invited.status_code, invited.data["status"], len(invited.data["interviews"])), (200, S.INTERVIEW_INVITED, 1))
        offered = self.hr.post(f"{base}offer/", {"start_date": "2027-03-01", "note": "Welcome aboard"}, format="json")
        self.assertEqual((offered.data["status"], offered.data["offer"]["status"]), (S.ACCEPTED, "EXTENDED"))
        self.assertEqual(self.hr.post(f"{base}offer/", {}, format="json").status_code, 409)

        mine = self.api.get(f"/api/v1/applications/{application.pk}/").data
        self.assertEqual((mine["status"], mine["offer"]["status"], mine["interviews"][0]["mode"]), (S.ACCEPTED, "EXTENDED", "video"))
        self.assertEqual([e["actor_type"] for e in mine["events"]][-3:], ["EMPLOYER"] * 3)
        kinds = set(Notification.objects.filter(user=self.user).values_list("kind", flat=True))
        self.assertLessEqual({"EMPLOYER_RESPONSE", "INTERVIEW_INVITATION", "OFFER", "APPLICATION_SUBMITTED"}, kinds)

        accepted = self.api.post(f"/api/v1/applications/{application.pk}/offer/accept/")
        self.assertEqual(accepted.data["offer"]["status"], "ACCEPTED")
        self.assertEqual(self.api.post(f"/api/v1/applications/{application.pk}/offer/decline/").status_code, 409)
        self.assertTrue(Notification.objects.filter(user=self.employer_user, kind="EMPLOYER_RESPONSE").exists())

    def test_reject_and_decline(self):
        application, _ = self.apply()
        rejected = self.hr.post(f"{APPLICANTS}{application.pk}/reject/", {"note": "Positions filled"}, format="json")
        self.assertEqual(rejected.data["status"], S.REJECTED)
        self.assertEqual(self.hr.post(f"{APPLICANTS}{application.pk}/offer/", {}, format="json").status_code, 409)  # final
        self.assertTrue(Notification.objects.filter(user=self.user, kind="REJECTION", body="Positions filled").exists())

        other_user, other_api = self.onboard("bola@example.com")
        other_api.post("/api/v1/agents/tasks/", {"workflow": "placement.find"}, format="json")
        self.run_workflow("placement.find", other_user)
        self.run_workflow("applications.submit", other_user)
        self.decide(AgentApproval.objects.get(status="PENDING", user=other_user), api=other_api)
        self.run_workflow("applications.submit", other_user)
        second = Application.objects.get(student=other_user.student_profile)
        self.hr.post(f"{APPLICANTS}{second.pk}/offer/", {}, format="json")
        declined = other_api.post(f"/api/v1/applications/{second.pk}/offer/decline/")
        self.assertEqual((declined.data["status"], declined.data["offer"]["status"]), (S.WITHDRAWN, "DECLINED"))

    def test_posting_closed_before_approval_is_not_delivered(self):
        self.find()
        self.hr.post(f"{OPPS}{self.posting_id}/close/")
        tasks = self.decide(AgentApproval.objects.get(status="PENDING"))
        self.assertEqual(tasks[0].status, "FAILED")
        self.assertEqual(Application.objects.get().status, S.FAILED)
        self.assertEqual(ApplicationSubmission.objects.count(), 0)
