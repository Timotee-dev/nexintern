from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from apps.agents.models import TaskStatus
from apps.applications.models import Application
from apps.companies.models import CompanyContact
from apps.companies import discovery, fetcher
from apps.companies.models import Company

from .base import PlacementBase
from .test_companies import FakeResponse, FakeWeb

SEARCH_ON = {"PLACEMENT_NATIONWIDE": False, "SEARCH_PROVIDER": "tavily", "SEARCH_API_KEY": "key", "FETCH_MIN_INTERVAL_SECONDS": 0}

RESULTS = [
    {"title": "Careers | Acme Engineering", "url": "https://acme-eng.com.ng/careers", "content": "Join Acme Engineering in Lagos."},
    {"title": "SIWES Jobs in Lagos | Jobberman", "url": "https://www.jobberman.com/jobs/siwes", "content": "100 jobs"},
    {"title": "How to write a SIWES report (with samples)", "url": "https://tech-notes.example/siwes-report", "content": "A guide"},
    {"title": "SIWES Unit - University of Somewhere", "url": "https://siwes.somewhere.edu.ng/", "content": "For our students"},
    {"title": "Acme Engineering on LinkedIn", "url": "https://www.linkedin.com/company/acme-eng", "content": "Followers"},
    {"title": "Naija Tech Daily - Home", "url": "https://naijatechdaily.example/", "content": "News about tech"},
    {"title": "Quiet Systems Ltd", "url": "https://quietsystems.example/", "content": "IT services in Lagos"},
]
SITES = {
    "https://acme-eng.com.ng": FakeResponse('<title>Acme Engineering</title><p>Engineering firm based in Lagos.</p><a href="/careers">Careers</a>'),
    "https://acme-eng.com.ng/careers": FakeResponse("<title>Careers</title><p>We welcome industrial training students each year. Write to hr@acme-eng.com.ng</p>"),
    "https://naijatechdaily.example": FakeResponse('<title>Naija Tech Daily</title><p>Latest gadget news and reviews from Nigeria.</p><a href="mailto:editor@naijatechdaily.example">Contact</a>'),
    "https://quietsystems.example": FakeResponse("<title>Quiet Systems</title><p>We are hiring. See our careers page. Lagos office.</p>"),
}


def provider(results=RESULTS, status=200):
    return mock.patch.object(discovery.requests, "post", return_value=mock.Mock(status_code=status, json=lambda: {"results": results}))


@override_settings(**SEARCH_ON)
class DiscoveryTests(PlacementBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        web = FakeWeb(SITES)
        self.enterContext(mock.patch.object(fetcher, "_http_get", web.get))
        self.enterContext(mock.patch.object(fetcher.socket, "getaddrinfo", web.resolve))
        self.web = web

    def test_queries_come_only_from_the_profile(self):
        queries = discovery.queries_for({"placement_type": "SIWES", "states": ["Lagos", "Ondo"], "industries": ["Technology"]}, "Computer Science")
        self.assertEqual(queries[0], "Technology company Lagos Nigeria official website careers internship")
        self.assertIn("Technology company Ondo Nigeria official website careers internship", queries)
        self.assertTrue(any("Computer Science" in q for q in queries))
        self.assertLessEqual(len(queries), settings.DISCOVERY_MAX_QUERIES)

    def test_a_state_named_in_the_request_is_searched_in_depth_town_by_town(self):
        with override_settings(DISCOVERY_FOCUS_QUERIES=60), provider() as search:
            task = self.find(request_text="software engineering roles in Ondo State")
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        queries = [c.kwargs["json"]["query"] for c in search.call_args_list if "query" in c.kwargs["json"]]
        self.assertGreaterEqual(len(queries), 40)
        self.assertTrue(all("Ondo" in q or "Nigeria" in q for q in queries[:30]))
        for town in ("Akure", "Owo", "Ikare", "Okitipupa"):
            self.assertTrue(any(town in q for q in queries), town)
        self.assertTrue(any("hospitals" in q for q in queries) and any("software and IT" in q for q in queries))  # small and large kinds
        check = next(s for s in task.steps.all() if s.name == "check_profile").output
        self.assertEqual((check["states"], check["focus"]), (["Ondo"], True))  # the request overrides the saved states

    def test_a_thin_state_widens_to_the_rest_of_nigeria_instead_of_coming_back_empty(self):
        with override_settings(DISCOVERY_FOCUS_MIN=25), provider():
            task = self.find(request_text="internship in Ondo State")
        discover = next(s for s in task.steps.all() if s.name == "discover").output
        self.assertTrue(discover["widened"])
        self.assertIn("widened to the rest of Nigeria", discover["note"])

    def test_a_site_we_cannot_fetch_still_counts_when_the_search_service_already_read_it(self):
        blocked = [{"title": "Kente Systems Akure", "url": "https://kentesystems.example/", "content": "IT firm in Akure",
                    "raw_content": "Kente Systems. We take interns every year. Write to careers@kentesystems.example or press@someoneelse.com"}]
        with provider(blocked):  # the fake web has no kentesystems.example, so our own fetch fails
            task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        application = Application.objects.get()
        self.assertEqual(application.opportunity.application_email, "careers@kentesystems.example")  # its own domain only, never someone else's
        self.assertFalse(CompanyContact.objects.filter(value="press@someoneelse.com").exists())

    def test_when_our_own_fetch_fails_the_search_service_reads_the_contact_page(self):
        leads = [{"title": "Ondo Farms Ltd", "url": "https://ondofarms.example/", "content": "Farm in Ondo"}]
        extract = {"results": [{"url": "https://ondofarms.example/contact", "raw_content": "Contact us: hr@ondofarms.example. Join our team."}]}

        def post(url, **kwargs):
            body = extract if url.endswith("/extract") else {"results": leads}
            return mock.Mock(status_code=200, json=lambda: body)

        with mock.patch.object(discovery.requests, "post", side_effect=post):
            task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        self.assertEqual(Application.objects.get().opportunity.application_email, "hr@ondofarms.example")

    def test_a_failing_ai_check_never_throws_an_organisation_away(self):
        from apps.agents.engine import RetryableError
        from apps.ai_engine import llm
        def complete(purpose, *args, **kwargs):
            raise RetryableError("down") if purpose == "employer_site_check" else llm.LLMUnavailable("off")  # everything else falls back to templates

        with mock.patch.object(llm, "configured", return_value=True), mock.patch.object(llm, "complete", side_effect=complete), provider():
            task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        # The AI being down never throws an organisation away: both sites that publish an address are kept for the student to review.
        self.assertEqual(sorted(a.opportunity.company.name for a in Application.objects.all()), ["Acme Engineering", "Naija Tech Daily"])

    def test_the_agent_finds_a_company_nobody_added_and_prepares_an_application(self):
        self.assertEqual(Company.objects.count(), 0)  # nothing was added by an admin or an employer
        with provider() as search:
            task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        self.assertIn("Lagos", search.call_args_list[0].kwargs["json"]["query"])  # nothing typed: the search follows her chosen state
        application = Application.objects.get()
        opportunity = application.opportunity
        self.assertEqual((opportunity.company.name, opportunity.application_email), ("Acme Engineering", "hr@acme-eng.com.ng"))
        # Found on the web is not the same as confirmed: it is labelled honestly.
        self.assertEqual((opportunity.evidence_level, opportunity.company.verification_status), ("UNCONFIRMED", "UNVERIFIED"))
        self.assertEqual(list(opportunity.company.locations.values_list("state", flat=True)), ["Lagos"])  # its own page says Lagos
        self.assertEqual(application.status, "AWAITING_APPROVAL")  # and still nothing is sent without the student

        summary = task.result["search"]
        self.assertTrue(summary["web_search_used"])
        self.assertEqual(sorted(o["company"] for o in summary["organisations_found"]), ["Acme Engineering", "Naija Tech Daily", "Quiet Systems Ltd"])
        reasons = {x["company"]: x["reason"] for x in summary["set_aside"]}
        self.assertIn("no careers, internship or SIWES information", reasons["Naija Tech Daily"])  # a news site with a contact email
        self.assertIn("No working email address", reasons["Quiet Systems Ltd"])  # hiring, but nowhere to write to
        # Job boards, schools, articles and social pages were never fetched or recorded.
        self.assertFalse([u for u in self.web.requested if "jobberman" in u or "edu.ng" in u or "tech-notes" in u or "linkedin" in u])
        self.assertEqual(Company.objects.count(), 3)

    def test_a_place_with_only_a_phone_number_gets_a_message_draft_not_an_email(self):
        from apps.applications.models import ApplicationDocument
        company = self.company()
        company.contacts.all().delete()
        company.contacts.create(kind="PHONE", value="08031234567", purpose="researched")
        with override_settings(SEARCH_PROVIDER=""):
            task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        application = Application.objects.get()
        self.assertEqual(application.opportunity.application_method, "PHONE")
        draft = application.documents.get(kind=ApplicationDocument.Kind.EMAIL_BODY).content
        self.assertIn("WhatsApp or SMS", draft.splitlines()[0])
        self.assertNotIn("Dear Hiring Team", draft)

    def test_without_a_search_key_it_says_so_and_carries_on(self):
        with override_settings(SEARCH_PROVIDER=""), provider() as search:
            task = self.find()
        search.assert_not_called()
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertIn("Web search is not switched on", task.result["message"])
        self.assertFalse(task.result["search"]["web_search_used"])

    def test_a_search_failure_does_not_sink_the_whole_request(self):
        self.company()  # one company already known
        with provider(status=401):
            task = self.find()
        self.assertEqual(task.status, TaskStatus.PARTIALLY_COMPLETED)  # search step failed, the rest ran
        self.assertEqual(Application.objects.count(), 1)

    def test_searches_are_cached_and_capped(self):
        with provider() as search:
            first = discovery.search("technology companies lagos")
            again = discovery.search("Technology companies Lagos")
        self.assertEqual((search.call_count, len(first), len(again)), (1, 7, 7))
        with override_settings(SEARCH_DAILY_LIMIT=1), provider() as search, self.assertRaises(discovery.PermanentError):
            discovery.search("a different query")
        search.assert_not_called()

    def test_other_providers_are_read_correctly(self):
        serper = mock.Mock(status_code=200, json=lambda: {"organic": [{"title": "A", "link": "https://a.example", "snippet": "s"}]})
        brave = mock.Mock(status_code=200, json=lambda: {"web": {"results": [{"title": "B", "url": "https://b.example", "description": "d"}]}})
        with override_settings(SEARCH_PROVIDER="serper"), mock.patch.object(discovery.requests, "post", return_value=serper) as post:
            self.assertEqual(discovery.search("q1")[0].url, "https://a.example")
            self.assertEqual((post.call_args.kwargs["headers"]["X-API-KEY"], post.call_args.kwargs["json"]["gl"]), ("key", "ng"))
        with override_settings(SEARCH_PROVIDER="brave"), mock.patch.object(discovery.requests, "get", return_value=brave):
            self.assertEqual(discovery.search("q2")[0].snippet, "d")

    @override_settings(LLM_API_KEY="k", LLM_MODEL_SMALL="small")
    def test_with_ai_on_a_publisher_is_set_aside_even_if_it_mentions_internships(self):
        SITES["https://naijatechdaily.example"] = FakeResponse('<p>Nigeria news. Internship tips weekly.</p><a href="mailto:editor@naijatechdaily.example">x</a>')
        self.addCleanup(SITES.__setitem__, "https://naijatechdaily.example", FakeResponse("<p>Latest gadget news from Nigeria.</p>"))

        def model(_model, messages, _max, **_options):
            text = messages[1]["content"]
            if "host a student" in messages[0]["content"]:
                return ('{"is_organisation_that_could_host_a_student": %s}' % ("false" if "naijatechdaily" in text else "true"), 50, 10)
            return ('{"accepts_siwes": "unclear", "accepts_interns": "unclear", "invites_applications": "unclear"}', 50, 10)
        with provider(), mock.patch("apps.ai_engine.llm._call", side_effect=model):
            task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        reasons = {x["company"]: x["reason"] for x in task.result["search"]["set_aside"]}
        self.assertIn("not an organisation that hosts students", reasons["Naija Tech Daily"])
        self.assertEqual([a.opportunity.company.name for a in Application.objects.all()], ["Acme Engineering"])


class DirectoryFilterTests(SimpleTestCase):
    def test_directories_and_business_news_are_not_employers(self):
        from apps.companies.discovery import Lead, usable_domain
        for url in ("https://rocketreach.co/x", "https://tracxn.com/d/y", "https://stocktitan.net/z", "https://africa.businessinsider.com/a"):
            self.assertIsNone(usable_domain(Lead("Some Firm", url, "")))
        self.assertIsNone(usable_domain(Lead("Acme Ltd company profile and email address", "https://acme.ng", "")))
        self.assertEqual(usable_domain(Lead("Acme Technologies", "https://acme.ng", "")), "acme.ng")


class PlacesTests(SimpleTestCase):
    def test_states_are_read_from_the_students_own_words(self):
        from apps.companies.places import states_in
        self.assertEqual(states_in("software engineering roles in Ondo State or Lagos"), ["Ondo", "Lagos"])
        self.assertEqual(states_in("anything in FCT please"), ["Abuja"])
        self.assertEqual(states_in("somewhere in Nigeria"), [])  # 'Niger' is not inside 'Nigeria'

    def test_every_state_has_towns_to_search(self):
        from apps.companies.places import TOWNS
        self.assertGreaterEqual(len(TOWNS), 37)
        self.assertTrue(all(len(t) >= 3 for t in TOWNS.values()))


class FieldTests(SimpleTestCase):
    def test_field_of_course(self):
        from apps.companies.discovery import field_of
        self.assertEqual(field_of("Medicinal Chemistry"), "science")
        self.assertEqual(field_of("Computer Science"), "ict")
        self.assertEqual(field_of("Accounting"), "business")
        self.assertEqual(field_of("Law"), "law")
        self.assertEqual(field_of("Mass Communication"), "media")
        self.assertEqual(field_of("Civil Engineering"), "engineering")
        self.assertEqual(field_of("Basket Weaving"), "general")
