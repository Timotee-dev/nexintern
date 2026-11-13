"""Company identity resolution: one real organization = one row, however many sources mention it."""
import re
from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone

from .models import Company, CompanyContact, CompanyLocation, CompanySource

# Words that do not distinguish one company from another.
_NOISE = {
    "ltd", "limited", "plc", "inc", "incorporated", "llc", "llp", "co", "company", "corp", "corporation",
    "nigeria", "nig", "ng", "the", "and", "group", "international", "intl", "global", "holdings", "services",
}
# Hosts many organizations share; never evidence that two records are the same company.
SHARED_HOSTS = {
    "facebook.com", "linkedin.com", "twitter.com", "x.com", "instagram.com", "youtube.com", "tiktok.com",
    "wa.me", "whatsapp.com", "linktr.ee", "google.com", "sites.google.com", "wordpress.com", "blogspot.com",
    "wixsite.com", "business.site", "jobberman.com", "myjobmag.com", "indeed.com", "glassdoor.com",
    "gmail.com", "yahoo.com", "outlook.com", "hotmail.com",
}


def normalize_name(name: str) -> str:
    """'Acme Technologies (Nig.) Ltd' -> 'acme technologies'."""
    words = re.sub(r"[^a-z0-9& ]+", " ", name.lower().replace("&", " and ")).split()
    kept = [w for w in words if w not in _NOISE]
    return " ".join(kept or words)[:255]


def domain_of(url_or_email: str) -> str | None:
    """Identity domain from a website or email address; None for shared hosts and anything unusable."""
    value = (url_or_email or "").strip().lower()
    if not value:
        return None
    if "@" in value and "/" not in value:
        host = value.rsplit("@", 1)[1]
    else:
        host = urlsplit(value if "//" in value else f"//{value}").hostname or ""
    host = host.removeprefix("www.").strip(".")
    if "." not in host or host in SHARED_HOSTS or any(host.endswith("." + shared) for shared in SHARED_HOSTS):
        return None
    return host[:255]


@transaction.atomic
def resolve_company(name: str, website: str = "", **fields) -> tuple[Company, bool]:
    """
    Find the existing record for this organization or create one. Returns (company, created).

    Match order: same website domain, then same normalized name, unless both sides have a
    domain and they differ (two different firms that share a name stay separate).
    Existing non-empty values are never overwritten; blanks are filled in.
    """
    name = " ".join(name.split())
    normalized, domain = normalize_name(name), domain_of(website)
    company = Company.objects.select_for_update().filter(domain=domain).first() if domain else None
    if company is None and normalized:
        for candidate in Company.objects.select_for_update().filter(normalized_name=normalized, deleted_at__isnull=True):
            if not (domain and candidate.domain and candidate.domain != domain):
                company = candidate
                break
    if company is None:
        return Company.objects.create(name=name, normalized_name=normalized, domain=domain, website=website, **fields), True

    updates = {"domain": domain, "website": website, **fields}
    changed = [f for f, value in updates.items() if value and not getattr(company, f)]
    for field in changed:
        setattr(company, field, updates[field])
    if changed:
        company.save(update_fields=[*changed, "updated_at"])
    return company, False


def add_source(company, url, source_type, *, title="", excerpt="", content_hash="") -> CompanySource:
    source, _ = CompanySource.objects.update_or_create(
        company=company, url=url[:1000],
        defaults={"source_type": source_type, "title": title[:300], "excerpt": excerpt, "content_hash": content_hash, "fetched_at": timezone.now()},
    )
    return source


def add_contact(company, kind, value, *, purpose="", source=None) -> CompanyContact:
    value = value.strip().lower() if kind == CompanyContact.Kind.EMAIL else value.strip()
    contact, _ = CompanyContact.objects.get_or_create(company=company, kind=kind, value=value[:500], defaults={"purpose": purpose, "source": source})
    return contact


def add_location(company, state, city="", address="") -> CompanyLocation:
    location, _ = CompanyLocation.objects.get_or_create(company=company, state=state.strip(), city=city.strip(), defaults={"address": address})
    return location
