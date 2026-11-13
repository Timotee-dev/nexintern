from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, User
from apps.agents.models import AgentTask
from apps.students.models import StudentProfile


class WorkerKilled(BaseException):
    """Simulates `kill -9`: not an Exception, so the engine gets no chance to clean up."""


@override_settings(AGENT_DISPATCH="db", AGENT_RETRY_BASE_SECONDS=10)
class BaseTest(TestCase):
    def setUp(self):
        cache.clear()  # throttle counters

    def make_user(self, email="ada@example.com", role=Role.STUDENT):
        user = User.objects.create_user(email=email, password="correct-horse-battery", full_name="Ada Obi", role=role)
        if role == Role.STUDENT:
            StudentProfile.objects.create(user=user)
        return user

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def expire_lease(self, task):
        """Stand-in for time passing after a worker died."""
        AgentTask.objects.filter(pk=task.pk).update(lease_expires_at=timezone.now() - timedelta(seconds=1))

    def make_due(self, task):
        AgentTask.objects.filter(pk=task.pk).update(next_run_at=timezone.now() - timedelta(seconds=1))


class PlacementBase(BaseTest):
    """A fully onboarded student, plus helpers to drive the placement workflows the way workers would."""

    def setUp(self):
        import shutil
        import tempfile

        super().setUp()
        self.media = tempfile.mkdtemp()
        self.enterContext(override_settings(MEDIA_ROOT=self.media))
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        self.user, self.api = self.onboard()

    def onboard(self, email="ada@example.com", states=("Lagos", "Ondo"), skills=("Python", "Django"), course="Computer Science"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from apps.students.models import StudentExperience, StudentPreference, StudentSkill
        from apps.students.services import get_or_create_skill
        from apps.universities.models import University

        from .test_students import make_docx

        user = self.make_user(email)
        user.phone = "08030000000"
        user.save()
        profile = user.student_profile
        profile.university, _ = University.objects.get_or_create(name="University of Medical Sciences, Ondo")
        profile.course_of_study, profile.academic_level, profile.state_of_residence = course, "300", "Ondo"
        profile.interests = "software engineering and AI"
        profile.save()
        from datetime import date

        StudentPreference.objects.create(student=profile, duration_months=6, expected_start_date=date(2027, 3, 1),
                                         preferred_states=list(states), preferred_industries=["Technology"])
        for name in skills:
            StudentSkill.objects.create(student=profile, skill=get_or_create_skill(name))
        StudentExperience.objects.create(student=profile, kind="PROJECT", title="Campus voting platform",
                                         description="Built the backend with Django. Used by 400 students.")
        api = self.client_for(user)
        res = api.post("/api/v1/documents/", {"kind": "CV", "file": SimpleUploadedFile("cv.docx", make_docx())}, format="multipart")
        assert res.status_code == 201, res.data
        return user, api

    def company(self, name="Acme Technologies", email="hr@acme.com.ng", state="Lagos", industry="Technology"):
        from apps.companies import services
        from apps.companies.models import CompanyContact

        company, _ = services.resolve_company(name, industry=industry)
        services.add_location(company, state, "Ikeja")
        if email:
            services.add_contact(company, CompanyContact.Kind.EMAIL, email, purpose="recruitment")
        return company

    def run_workflow(self, workflow, user=None):
        """Run every queued task of this workflow once, as a worker would. Returns the tasks."""
        from apps.agents import engine

        tasks = list(AgentTask.objects.filter(workflow=workflow, user=user or self.user).order_by("created_at"))
        for task in tasks:
            engine.run_task(task.pk)
            task.refresh_from_db()
        return tasks

    def find(self, **input):
        res = self.api.post("/api/v1/agents/tasks/", {"workflow": "placement.find", "input": input}, format="json")
        assert res.status_code == 202, res.data
        task = self.run_workflow("placement.find")[-1]
        self.run_workflow("applications.submit")
        return task

    def decide(self, approval, action="approve", api=None):
        res = (api or self.api).post(f"/api/v1/approvals/{approval.pk}/{action}/")
        assert res.status_code == 200, res.data
        return self.run_workflow("applications.submit")
