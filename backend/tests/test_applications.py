from django.db import IntegrityError, transaction

from apps.agents.models import AgentApproval, AgentTask
from apps.applications.models import Application, ApplicationEvent, ApplicationSubmission
from apps.applications.models import ApplicationStatus as S
from apps.applications.services import SUBMISSION_APPROVAL_KIND, InvalidTransition, transition
from apps.companies.models import Company
from apps.opportunities.models import Opportunity

from .base import BaseTest

AGENT = ApplicationEvent.ActorType.AGENT


class ApplicationIntegrityTest(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        company = Company.objects.create(name="Acme Ltd", normalized_name="acme")
        self.opportunity = Opportunity.objects.create(company=company, title="SIWES intern", kind=Opportunity.Kind.SIWES)
        self.app = Application.objects.create(student=self.user.student_profile, opportunity=self.opportunity)

    def advance(self, *statuses):
        for status in statuses:
            transition(self.app, status, actor_type=AGENT)

    def approval(self, status):
        task = AgentTask.objects.create(user=self.user, workflow="test.apply")
        return AgentApproval.objects.create(
            task=task, user=self.user, application=self.app, kind=SUBMISSION_APPROVAL_KIND,
            payload={"to": "hr@acme.example"}, payload_hash="x" * 64, status=status,
        )

    def test_cannot_submit_without_student_approval(self):
        self.advance(S.MATCHED, S.DOCUMENTS_PREPARED, S.AWAITING_APPROVAL, S.APPROVED)
        with self.assertRaises(InvalidTransition):
            transition(self.app, S.SUBMITTING, actor_type=AGENT)
        self.approval(AgentApproval.Status.REJECTED)
        with self.assertRaises(InvalidTransition):
            transition(self.app, S.SUBMITTING, actor_type=AGENT)
        self.approval(AgentApproval.Status.APPROVED)
        self.advance(S.SUBMITTING)

    def test_cannot_claim_submitted_without_delivery_evidence(self):
        self.advance(S.MATCHED, S.DOCUMENTS_PREPARED, S.AWAITING_APPROVAL, S.APPROVED)
        approval = self.approval(AgentApproval.Status.APPROVED)
        self.advance(S.SUBMITTING)
        submission = ApplicationSubmission.objects.create(
            application=self.app, approval=approval, channel="EMAIL", destination="hr@acme.example", idempotency_key="k1"
        )
        with self.assertRaises(InvalidTransition):  # a PENDING attempt (e.g. a prepared draft) is not a submission
            transition(self.app, S.SUBMITTED, actor_type=AGENT)
        submission.status, submission.provider_reference = ApplicationSubmission.Status.SENT, "gmail-msg-123"
        submission.save()
        self.advance(S.SUBMITTED)
        self.assertIsNotNone(self.app.submitted_at)

    def test_cannot_skip_stages(self):
        for target in (S.SUBMITTED, S.APPROVED, S.ACCEPTED, S.SUBMITTING):
            with self.assertRaises(InvalidTransition):
                transition(self.app, target, actor_type=AGENT)

    def test_every_change_is_recorded(self):
        self.advance(S.MATCHED, S.DOCUMENTS_PREPARED)
        history = list(self.app.events.values_list("from_status", "to_status"))
        self.assertEqual(history, [(S.DISCOVERED, S.MATCHED), (S.MATCHED, S.DOCUMENTS_PREPARED)])

    def test_duplicates_are_impossible_at_the_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Application.objects.create(student=self.user.student_profile, opportunity=self.opportunity)
        approval = self.approval(AgentApproval.Status.APPROVED)
        make = lambda: ApplicationSubmission.objects.create(  # noqa: E731
            application=self.app, approval=approval, channel="EMAIL", destination="hr@acme.example", idempotency_key="same"
        )
        make()
        with self.assertRaises(IntegrityError), transaction.atomic():
            make()
