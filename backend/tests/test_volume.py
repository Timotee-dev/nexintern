import random
from datetime import timedelta

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from tests.base import BaseTest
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
        self.assertEqual(len(first), 36)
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


@override_settings(DISCOVERY_CURATED_PER_RUN=60)
class CuratedPlacementTests(BaseTest):
    """Researched places go in with checked contacts, best first, and never as 'accepting students'."""

    def setUp(self):
        from types import SimpleNamespace
        super().setUp()
        self.user = self.make_user("c@x.ng")
        self.ctx = SimpleNamespace(task=SimpleNamespace(user=self.user, pk=1))

    def run_add(self, **kw):
        from apps.companies import discovery
        ids, found = [], []
        count = discovery.add_curated(self.ctx, {"states": ["Oyo"]}, ids, found, only_states=["Oyo"], **kw)
        return count, ids, found

    def test_adds_ibadan_places_with_contacts_and_a_researched_mark(self):
        from apps.companies.models import Company, CompanyContact
        count, ids, found = self.run_add()
        self.assertGreater(count, 20)
        parach = Company.objects.get(name="Parach Computers")
        self.assertTrue(parach.verifications.filter(method="researched_list").exists())
        self.assertTrue(parach.contacts.filter(kind=CompanyContact.Kind.EMAIL, value="parachcomputers@gmail.com").exists())
        self.assertEqual(parach.verification_status, "UNVERIFIED")

    def test_researched_places_skip_the_web_gate(self):
        from apps.companies import discovery
        from apps.companies.models import Company
        self.run_add()
        self.assertFalse(discovery.came_from_search(Company.objects.get(name="Parach Computers")))

    def test_bounced_paused_and_other_state_places_are_left_out(self):
        from apps.companies.models import Company, CompanyContact
        self.run_add()
        self.assertFalse(Company.objects.filter(name="Neobot Tech").exists())
        self.assertFalse(CompanyContact.objects.filter(value__in=["info@cloud23.co", "hello@liteinnovations.com", "info@solarpocha.com"]).exists())
        from apps.companies import discovery
        ids, found = [], []
        self.assertEqual(discovery.add_curated(self.ctx, {"states": ["Lagos"]}, ids, found, only_states=["Lagos"]), 0)

    def test_media_mailbox_is_usable_when_checked_by_hand(self):
        from apps.companies.models import Company
        from apps.opportunities.services import ensure_speculative_opportunity
        self.run_add()
        opp = ensure_speculative_opportunity(Company.objects.get(name="HeyFood"))
        self.assertEqual(opp.application_email, "media@heyfood.africa")
        self.assertEqual(opp.evidence_level, "UNCONFIRMED")
        self.assertIn("Why it is listed", opp.description)

    def test_top_picks_come_first_and_fee_places_last(self):
        from apps.companies import discovery
        count, ids, found = self.run_add()
        names = [f["company"] for f in found]
        self.assertEqual(names[0] in {"Parach Computers", "Bincom Dev Center", "Crop2Cash", "Tranarc Solutions", "HeyFood", "Digikraaft Systems", "Big Field Digital", "IITA", "Charis Blueweb Technologies", "Next Switch Ltd"}, True)
        fee = [r["name"] for r in discovery.curated_placements() if r["pay"] == "fee"]
        self.assertTrue(all(n in fee for n in names[-2:]) or len(found) < 40)

    def test_running_twice_does_not_duplicate(self):
        from apps.companies.models import Company
        self.run_add(); n = Company.objects.count(); self.run_add()
        self.assertEqual(Company.objects.count(), n)

    def test_data_file_has_no_personal_status(self):
        import json
        from apps.companies import discovery
        raw = discovery.CURATED_FILE.read_text(encoding="utf-8")
        for word in ("CALLED YOU", "REPLIED", "teetimo29", "Applied"):
            self.assertNotIn(word, raw)
        for row in json.loads(raw):
            self.assertTrue(row["name"] and row["state"] and row["fit"] in ("top", "good", "backup"))


class SiwesListHarvestTests(BaseTest):
    def test_company_addresses_on_a_siwes_list_become_leads(self):
        from types import SimpleNamespace
        from unittest import mock
        from apps.companies import discovery, fetcher
        from apps.companies.models import Company
        page = fetcher.Page("https://school.example.ng/list", 200, "SIWES employers", "Acme Ltd info@acme-ng.com, Bola bola@gmail.com, hr@zenith.com.ng", [], [], "h")
        fake = SimpleNamespace(fetch=lambda url: page, FetchBlocked=fetcher.FetchBlocked, FetchFailed=fetcher.FetchFailed)
        ctx = SimpleNamespace(use_tool_call=lambda: None)
        found, ids = [], []
        discovery._harvest(ctx, discovery.Lead("Companies that accept SIWES", page.url, ""), found, ids, {"rejected": 0, "harvested": 0}, fake)
        domains = set(Company.objects.values_list("domain", flat=True))
        self.assertIn("acme-ng.com", domains)
        self.assertIn("zenith.com.ng", domains)
        self.assertNotIn("gmail.com", domains)

    def test_nationwide_queries_ask_for_siwes_employers_in_other_states(self):
        qs = discovery.queries_for({"states": [], "nationwide": True}, "Computer Science", random.Random(3))
        self.assertGreaterEqual(len([q for q in qs if "accept SIWES students" in q]), 3)
