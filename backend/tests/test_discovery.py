from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from apps.agents.models import TaskStatus
from apps.applications.models import Application
from apps.companies import discovery, fetcher
from apps.companies.models import Company

from .base import PlacementBase
from .test_companies import FakeResponse, FakeWeb

SEARCH_ON = {"SEARCH_PROVIDER": "tavily", "SEARCH_API_KEY": "key", "FETCH_MIN_INTERVAL_SECONDS": 0}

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
    "https://naijatechdaily.example": FakeResponse('<title>Naija Tech Daily</title><p>Latest gadget news and reviews.</p><a href="mailto:editor@naijatechdaily.example">Contact</a>'),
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
        self.assertEqual(queries[0], "Technology companies in Lagos Nigeria SIWES industrial training students")
        self.assertIn("Technology companies in Ondo Nigeria SIWES industrial training students", queries)
        self.assertTrue(any("Computer Science" in q for q in queries))
        self.assertLessEqual(len(queries), 4)

    def test_the_agent_finds_a_company_nobody_added_and_prepares_an_application(self):
        self.assertEqual(Company.objects.count(), 0)  # nothing was added by an admin or an employer
        with provider() as search:
            task = self.find()
        self.assertEqual(task.status, TaskStatus.COMPLETED, task.last_error)
        self.assertEqual(search.call_args_list[0].kwargs["json"]["query"].split(" companies")[0], "Technology")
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
        self.assertIn("No public contact address", reasons["Quiet Systems Ltd"])  # hiring, but nowhere to write to
        # Job boards, schools, articles and social pages were never fetched or recorded.
        self.assertFalse([u for u in self.web.requested if "jobberman" in u or "edu.ng" in u or "tech-notes" in u or "linkedin" in u])
        self.assertEqual(Company.objects.count(), 3)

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
        SITES["https://naijatechdaily.example"] = FakeResponse('<p>News. Internship tips weekly.</p><a href="mailto:editor@naijatechdaily.example">x</a>')
        self.addCleanup(SITES.__setitem__, "https://naijatechdaily.example", FakeResponse("<p>Latest gadget news.</p>"))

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
