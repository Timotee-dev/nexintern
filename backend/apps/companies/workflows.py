"""
Website research: read a company's own public pages and record what is literally there.

No model is involved. It collects contact addresses and notes which pages use the words
"SIWES", "industrial training" or "intern". A page using those words is recorded as exactly
that, a mention with its source URL. It is NOT a claim that the company is taking students;
deciding that is the research agent's job (AI phase), working from these stored sources.
"""
import re
from urllib.parse import urlsplit

from django.utils import timezone

from apps.agents.engine import PermanentError, RetryableError, Step, Workflow, register

from . import fetcher, services
from .models import Company, CompanyContact, CompanySource

WEBSITE_RESEARCH = "companies.research_website"
MAX_PAGES = 5

EMAIL = re.compile(r"[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24}", re.I)
NOT_EMAIL_ENDINGS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")
RECRUITMENT_MAILBOX = re.compile(r"^(hr|careers?|jobs?|recruit\w*|talent|intern\w*|siwes|people|hiring|vacanc\w*)\b", re.I)
RELEVANT_LINK = re.compile(r"career|job|vacanc|intern|siwes|industrial|graduate|trainee|recruit|work-?with|join|contact|about", re.I)
CAREER_LINK = re.compile(r"career|job|vacanc|intern|siwes|industrial|graduate|trainee|recruit|work-?with|join", re.I)
MENTIONS = {
    "siwes": re.compile(r"\bsiwes\b|students?\s+industrial\s+work\s+experience", re.I),
    "industrial_training": re.compile(r"\bindustrial\s+(training|attachment)\b", re.I),
    "internship": re.compile(r"\bintern(ship)?s?\b", re.I),
}


def _company(ctx) -> Company:
    company = Company.objects.filter(pk=ctx.input.get("company_id"), deleted_at__isnull=True).first()
    if company is None:
        raise PermanentError("Company not found.")
    if not company.website:
        raise PermanentError("The company has no website on record to research.")
    return company


def _fetch(ctx, url):
    ctx.use_tool_call()
    try:
        return fetcher.fetch(url)
    except fetcher.FetchBlocked as exc:
        raise PermanentError(str(exc)) from exc
    except fetcher.FetchFailed as exc:
        raise RetryableError(str(exc)) from exc


AT = re.compile(r"\s*[\[\(\{]\s*at\s*[\]\)\}]\s*|\s+\bat\b\s+(?=[a-z0-9-]+\s*(?:\[dot\]|\(dot\)|\.))", re.I)
DOT = re.compile(r"\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*", re.I)


def deobfuscate(text: str) -> str:
    """'info [at] firm [dot] com' is how people hide an address from bots; a person reads it as an address."""
    return DOT.sub(".", AT.sub("@", text))


def _read(page) -> dict:
    emails = {e for e in page.emails + EMAIL.findall(deobfuscate(page.text)) if not e.lower().endswith(NOT_EMAIL_ENDINGS)}
    return {
        "url": page.url,
        "title": page.title,
        "emails": sorted(e.lower() for e in emails)[:10],
        "mentions": sorted(name for name, pattern in MENTIONS.items() if pattern.search(page.text)),
    }


def _store(company, page, source_type):
    excerpt = page.text[:4000]
    services.add_source(company, page.url, source_type, title=page.title, excerpt=excerpt, content_hash=page.content_hash)


def read_home(ctx, company) -> dict:
    page = _fetch(ctx, company.website)
    _store(company, page, CompanySource.SourceType.OFFICIAL_WEBSITE)
    site = services.domain_of(page.url)
    seen, links = {page.url.rstrip("/")}, []
    for url, anchor in page.links:
        if services.domain_of(url) != site or url.rstrip("/") in seen:
            continue  # stay on the company's own site
        if RELEVANT_LINK.search(urlsplit(url).path) or RELEVANT_LINK.search(anchor):
            seen.add(url.rstrip("/"))
            links.append(url)
    links.sort(key=lambda u: 0 if CAREER_LINK.search(u) else 1)
    return {"home": _read(page), "links": links[:MAX_PAGES]}


def read_pages(ctx, company, links) -> dict:
    pages, skipped = [], []
    for url in links:
        ctx.heartbeat()
        try:
            page = _fetch(ctx, url)
        except (PermanentError, RetryableError) as exc:
            skipped.append({"url": url, "reason": str(exc)[:200]})  # one bad page does not sink the rest
            continue
        kind = CompanySource.SourceType.CAREER_PAGE if CAREER_LINK.search(url) else CompanySource.SourceType.OFFICIAL_WEBSITE
        _store(company, page, kind)
        pages.append(_read(page))
    return {"pages": pages, "skipped": skipped}


def save_findings(company, pages, skipped) -> dict:
    contacts, mentions = [], {}
    for page in pages:
        source = CompanySource.objects.filter(company=company, url=page["url"]).first()
        for email in page["emails"]:
            purpose = "recruitment" if RECRUITMENT_MAILBOX.match(email.split("@")[0]) else "general"
            services.add_contact(company, CompanyContact.Kind.EMAIL, email, purpose=purpose, source=source)
            contacts.append(email)
        for mention in page["mentions"]:
            mentions.setdefault(mention, []).append(page["url"])
    company.last_checked_at = timezone.now()
    company.save(update_fields=["last_checked_at", "updated_at"])
    return {
        "pages_read": len(pages),
        "pages_skipped": skipped,
        "contacts_found": sorted(set(contacts)),
        "mentions": mentions,  # word -> pages that use it. Evidence to review, not confirmation of openings.
    }


def research_site(ctx, company) -> dict:
    """The whole read in one call, for workflows that research several companies in one step."""
    home = read_home(ctx, company)
    rest = read_pages(ctx, company, home["links"])
    pages = [home["home"], *rest["pages"]]
    if not any(p["emails"] for p in pages):
        # No address on the pages it linked to: the usual contact pages are worth one try each.
        base = company.website.rstrip("/")
        tried = {p["url"].rstrip("/") for p in pages}
        guesses = [u for u in (f"{base}/contact", f"{base}/contact-us") if u not in tried]
        extra = read_pages(ctx, company, guesses)
        pages += extra["pages"]
        rest["skipped"] += extra["skipped"]
    return save_findings(company, pages, rest["skipped"])


def _home(ctx):
    return read_home(ctx, _company(ctx))


def _pages(ctx):
    return read_pages(ctx, _company(ctx), ctx.outputs["home"]["links"])


def _save(ctx):
    rest = ctx.outputs.get("pages") or {}
    return save_findings(_company(ctx), [ctx.outputs["home"]["home"], *rest.get("pages", [])], rest.get("skipped", []))


register(Workflow(
    name=WEBSITE_RESEARCH,
    description="Read a company's public website and store contacts and sources. Admin-started for now.",
    steps=(Step("home", _home), Step("pages", _pages, critical=False), Step("save", _save)),
))
