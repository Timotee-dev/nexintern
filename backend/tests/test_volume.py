import random
from datetime import timedelta

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from apps.agents.models import AgentApproval, AgentTask
from apps.applications.models import Application
from apps.applications.services import SUBMISSION_APPROVAL_KIND
from apps.companies import discovery
from apps.companies.models import CompanyContact
from apps.opportunities import matching
from apps.opportunities.models import Opportunity, OpportunityLocation
from apps.opportunities.services import best_contact

from .base import PlacementBase


class ReachTests(SimpleTestCase):
    def test_nationwide_queries_sweep_many_sectors_and_differ_between_runs(self):
        wanted = {"states": ["Ondo"], "industries": [], "placement_type": "SIWES", "nationwide": True}
        with override_settings(DISCOVERY_MAX_QUERIES=24):
            first = discovery.queries_for(wanted, "Computer Science", random.Random("a"))
            second = discovery.queries_for(wanted, "Computer Science", random.Random("b"))
        self.assertEqual(len(first), 24)
        self.assertNotEqual(first, second)  # a different slice each run
        self.assertTrue(first[0].startswith("Computer Science company Ondo"))  # the student's own states come first
        sectors = {s for s in discovery.SECTORS if any(s in q for q in first)}
        self.assertGreaterEqual(len(sectors), 12)

    def test_without_nationwide_only_the_students_states_are_searched(self):
        wanted = {"states": ["Ondo"], "industries": [], "placement_type": "SIWES"}
        queries = discovery.queries_for(wanted, "Computer Science")
        self.assertTrue(all("Ondo" in q for q in queries))

    def test_builtin_list_is_large_unique_and_well_formed(self):
        rows = discovery.seed_organisations()
        self.assertGreaterEqual(len(rows), 120)
        domains = [r[1] for r in rows]
        self.assertEqual(len(domains), len(set(domains)))
        self.assertTrue(all("." in d and "/" not in d and " " not in d for d in domains))
        self.assertGreaterEqual(len({r[2] for r in rows}), 12)  # many sectors
        self.assertGreaterEqual(len({r[3] for r in rows}), 8)  # many states


class ContactChoiceTests(SimpleTestCase):
    class C:
        def __init__(self, value, purpose="general"):
            self.value, self.purpose = value, purpose

    def test_recruitment_mailbox_first_then_company_mailbox_never_noreply_or_press(self):
        C = self.C
        self.assertEqual(best_contact([C("john.doe@x.ng"), C("info@x.ng"), C("hr@x.ng", "recruitment")]).value, "hr@x.ng")
        self.assertEqual(best_contact([C("john.doe@x.ng"), C("info@x.ng")]).value, "info@x.ng")
        self.assertIsNone(best_contact([C("noreply@x.ng"), C("press@x.ng"), C("privacy@x.ng")]))


class NationwideMatchTests(PlacementBase):
    def test_other_states_are_a_lower_score_not_a_blocker_when_looking_nationwide(self):
        company = self.company("Kano Co", email=None, state="Kano")
        opportunity = Opportunity.objects.create(company=company, title="x", kind="SIWES", evidence_level="UNCONFIRMED")
        OpportunityLocation.objects.create(opportunity=opportunity, state="Kano")
        profile = self.user.student_profile
        strict = matching.evaluate(matching.StudentSnapshot.of(profile), opportunity)
        wide = matching.evaluate(matching.StudentSnapshot.of(profile, anywhere=True), opportunity)
        self.assertFalse(strict.eligible)
        self.assertTrue(wide.eligible)
        location = next(f for f in wide.factors if f["factor"] == "location")
        self.assertEqual(location["value"], 0.4)


@override_settings(EMAIL_DAILY_SEND_LIMIT=3)
class ApproveAllTests(PlacementBase):
    def waiting(self, n):
        out = []
        for i in range(n):
            company = self.company(f"Firm {i}", email=f"hr@firm{i}.ng")
            opportunity = Opportunity.objects.create(company=company, title="x", kind="SIWES")
            application = Application.objects.create(student=self.user.student_profile, opportunity=opportunity)
            task = AgentTask.objects.create(user=self.user, workflow="applications.submit", status="WAITING_FOR_APPROVAL")
            out.append(AgentApproval.objects.create(task=task, user=self.user, application=application, kind=SUBMISSION_APPROVAL_KIND,
                                                    payload={}, payload_hash="h" * 64, status="PENDING", expires_at=timezone.now() + timedelta(days=3)))
        return out

    def test_approves_up_to_the_daily_limit_and_leaves_the_rest_waiting(self):
        approvals = self.waiting(5)
        api = self.client_for(self.user)
        summary = api.get("/api/v1/approvals/batch-summary/").json()
        self.assertEqual((summary["waiting"], summary["can_approve_now"]), (5, 3))
        done = api.post("/api/v1/approvals/approve-all/", {}, format="json").json()
        self.assertEqual((done["approved_now"], done["waiting"], done["can_approve_now"]), (3, 2, 0))
        again = api.post("/api/v1/approvals/approve-all/", {}, format="json").json()
        self.assertEqual(again["approved_now"], 0)  # today's limit is used
        self.assertEqual(AgentApproval.objects.filter(pk__in=[a.pk for a in approvals], status="APPROVED").count(), 3)

    def test_someone_elses_approvals_are_untouched(self):
        self.waiting(2)
        other = self.make_user("bola@example.com")
        done = self.client_for(other).post("/api/v1/approvals/approve-all/", {}, format="json").json()
        self.assertEqual(done["approved_now"], 0)


class HiddenAddressTests(SimpleTestCase):
    def test_cloudflare_protected_address_is_decoded(self):
        from apps.companies.fetcher import cf_decode, parse_html
        key = 0x2a
        encoded = "%02x" % key + "".join("%02x" % (ord(c) ^ key) for c in "hr@acme.com.ng")
        self.assertEqual(cf_decode(encoded), "hr@acme.com.ng")
        page = parse_html(f'<a href="/cdn-cgi/l/email-protection#{encoded}">x</a><span data-cfemail="{encoded}"></span>', "https://acme.com.ng")
        self.assertIn("hr@acme.com.ng", page[3])

    def test_spelled_out_address_is_read(self):
        from apps.companies.workflows import deobfuscate, EMAIL
        self.assertEqual(EMAIL.findall(deobfuscate("write to info [at] acme [dot] com [dot] ng today")), ["info@acme.com.ng"])


class StandingSearchTests(PlacementBase):
    def setUp(self):
        super().setUp()
        from django.utils import timezone as tz
        self.user.student_profile.onboarding_completed_at = tz.now()
        self.user.student_profile.save()

    def searches(self):
        return AgentTask.objects.filter(user=self.user, workflow="placement.find")

    def test_a_search_starts_by_itself_then_waits_for_the_interval(self):
        from apps.agents import scheduling
        self.assertEqual(scheduling.start_due_searches(), 1)
        self.assertEqual(self.searches().count(), 1)
        self.assertEqual(scheduling.start_due_searches(), 0)  # one is already running
        self.searches().update(status="COMPLETED")
        self.assertEqual(scheduling.start_due_searches(), 0)  # not due yet
        later = timezone.now() + timedelta(hours=13)
        self.assertEqual(scheduling.start_due_searches(later), 1)
        self.assertEqual(self.searches().count(), 2)

    def test_switched_off_means_no_search(self):
        from apps.agents import scheduling
        response = self.api.put("/api/v1/agents/auto-search/", {"enabled": False, "focus": "software in Ondo State"}, format="json")
        self.assertEqual((response.status_code, response.data["enabled"]), (200, False))
        self.assertEqual(scheduling.start_due_searches(), 0)
        self.api.put("/api/v1/agents/auto-search/", {"enabled": True}, format="json")
        self.assertEqual(scheduling.start_due_searches(), 1)
        self.assertEqual(self.searches().get().input["request_text"], "software in Ondo State")

    def test_no_new_search_while_a_pile_of_drafts_is_unread(self):
        from apps.agents import scheduling
        with override_settings(PLACEMENT_AUTO_PENDING_CAP=0):
            self.assertEqual(scheduling.start_due_searches(), 0)


class TownsAreStatesTests(SimpleTestCase):
    def test_a_town_in_the_request_names_its_state(self):
        from apps.companies import places
        self.assertEqual(places.states_in("software development in lagos, ibadan and abuja"), ["Lagos", "Oyo", "Abuja"])


class WorkerIndependenceTests(SimpleTestCase):
    def test_a_scheduler_error_never_stops_tasks_from_running(self):
        from io import StringIO
        from unittest import mock
        from apps.agents import engine, scheduling
        from apps.agents.management.commands.agent_worker import Command

        command = Command(stdout=StringIO(), stderr=StringIO())
        with mock.patch.object(scheduling, "start_due_searches", side_effect=AttributeError("boom")), \
                mock.patch.object(engine, "find_runnable", return_value=["task-1"]), \
                mock.patch.object(engine, "run_task", return_value="COMPLETED") as run:
            command.work(0, True)
        run.assert_called_once_with("task-1")
        self.assertIn("standing-search scheduler error", command.stderr.getvalue())
