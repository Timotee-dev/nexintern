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
