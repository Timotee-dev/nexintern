"""Turning research into opportunities, without ever claiming more than the sources show."""
import re
from typing import Literal

from django.utils import timezone
from pydantic import BaseModel

from apps.ai_engine import llm
from apps.companies.models import CompanyContact

from .models import Opportunity, OpportunityLocation

E = Opportunity.Evidence


GOOD_BOXES = ("hr", "career", "careers", "jobs", "recruit", "recruitment", "talent", "intern", "internship", "siwes", "people", "hiring",
              "info", "contact", "hello", "enquiries", "enquiry", "office", "admin", "mail", "business", "team")
NEVER_BOXES = ("noreply", "no-reply", "donotreply", "privacy", "legal", "abuse", "press", "media", "security", "dpo", "complaints", "webmaster", "unsubscribe")


_CHECK_RANK = {"VALID": 0, "RISKY": 1, "UNCHECKED": 2}
FREE_MAIL = ("gmail.com", "yahoo.com", "yahoo.co.uk", "ymail.com", "hotmail.com", "outlook.com", "live.com", "aol.com", "icloud.com", "proton.me", "protonmail.com", "rocketmail.com")


def is_trusted_address(contact) -> bool:
    """
    Safe to send without the student reading it first? A mailbox the mail server confirmed, or an address on the
    organisation's own domain that is not a catch-all guess. A free-mail address (gmail, yahoo...) or an unchecked one
    is more likely to bounce, so it always waits for the student.
    """
    status = getattr(contact, "check_status", "")
    if status == "INVALID":
        return False
    if status == "VALID":
        return True
    domain = contact.value.split("@")[-1].lower()
    if domain in FREE_MAIL:
        return False
    company_domain = (getattr(getattr(contact, "company", None), "domain", None) or "").lower().removeprefix("www.")
    return status == "RISKY" and bool(company_domain) and (domain == company_domain or domain.endswith("." + company_domain) or company_domain.endswith("." + domain))


def rank_contacts(contacts):
    """Usable email contacts, best first. Addresses that failed the check are left out entirely."""
    # an address someone checked by hand ("researched") is trusted by name, but not if the mail check says it bounces
    usable = [c for c in contacts if getattr(c, "check_status", "") != "INVALID"
              and (c.purpose == "researched" or not c.value.split("@")[0].lower().startswith(NEVER_BOXES))]

    def box(c):
        local = c.value.split("@")[0].lower()
        return 0 if c.purpose in ("recruitment", "researched") else 1 if local in GOOD_BOXES else 2

    own = lambda c: 0 if c.value.split("@")[-1] == getattr(getattr(c, "company", None), "domain", None) else 1  # its own address first
    free = lambda c: 1 if c.value.split("@")[-1].lower() in FREE_MAIL else 0  # gmail and yahoo boxes bounce more: last resort
    return sorted(usable, key=lambda c: (_CHECK_RANK.get(getattr(c, "check_status", ""), 2), free(c), own(c), box(c)))


def best_contact(contacts):
    """A confirmed mailbox first; then recruitment, then a general company mailbox; never a no-reply, press, privacy or bounced address."""
    ranked = rank_contacts(contacts)
    return ranked[0] if ranked else None


def best_phone(company):
    phone = company.contacts.filter(kind=CompanyContact.Kind.PHONE).order_by("created_at").first()
    return phone.value if phone else ""


def ensure_speculative_opportunity(company):
    """
    A company we can reach but that has not advertised anything becomes one speculative opportunity, labelled
    UNCONFIRMED ("potentially suitable; no confirmed availability"). It is reached by email when there is a usable
    address, otherwise by phone or WhatsApp. Returns None when there is neither.
    """
    contacts = list(company.contacts.filter(kind=CompanyContact.Kind.EMAIL).select_related("source", "company"))
    contact, phone = best_contact(contacts), best_phone(company)
    existing = company.opportunities.filter(posted_by__isnull=True, kind__in=[Opportunity.Kind.SPECULATIVE, Opportunity.Kind.SIWES, Opportunity.Kind.INTERNSHIP]).first()
    if existing:
        changed = []
        if contact and existing.application_email != contact.value and (not existing.application_email or
                                                                        company.contacts.filter(kind="EMAIL", value=existing.application_email, check_status="INVALID").exists()):
            existing.application_email, existing.application_method = contact.value, Opportunity.Method.EMAIL
            changed += ["application_email", "application_method"]
        elif not contact and existing.application_email and company.contacts.filter(kind="EMAIL", value=existing.application_email, check_status="INVALID").exists():
            existing.application_email = ""  # it bounces: do not write to it
            existing.application_method = Opportunity.Method.PHONE if phone else Opportunity.Method.UNKNOWN
            changed += ["application_email", "application_method"]
        if phone and not existing.application_phone:
            existing.application_phone = phone
            changed.append("application_phone")
            if existing.application_method == Opportunity.Method.UNKNOWN:
                existing.application_method = Opportunity.Method.PHONE
                changed.append("application_method")
        if changed:
            existing.save(update_fields=[*changed, "updated_at"])
        return existing if (existing.application_email or existing.application_phone) else None
    if contact is None and not phone:
        return None
    researched = contact.source if contact and contact.source and contact.source.source_type == "OTHER_PUBLIC" and contact.purpose == "researched" else None
    if researched is None and phone:
        phone_source = company.contacts.filter(kind=CompanyContact.Kind.PHONE, source__source_type="OTHER_PUBLIC").select_related("source").first()
        researched = phone_source.source if phone_source else None
    opportunity = Opportunity.objects.create(
        company=company, title=f"Placement application to {company.name}", kind=Opportunity.Kind.SPECULATIVE,
        evidence_level=E.UNCONFIRMED, application_method=Opportunity.Method.EMAIL if contact else Opportunity.Method.PHONE,
        application_email=contact.value if contact else "", application_phone=phone,
        source=(contact.source if contact else None), last_checked_at=timezone.now(),
        description=researched.excerpt if researched else "",
    )
    for location in company.locations.all():
        OpportunityLocation.objects.get_or_create(opportunity=opportunity, state=location.state, city=location.city)
    return opportunity


class EvidenceVerdict(BaseModel):
    accepts_siwes: Literal["yes", "no", "unclear"]
    accepts_interns: Literal["yes", "no", "unclear"]
    invites_applications: Literal["yes", "no", "unclear"]
    quote: str = ""


_SYSTEM = (
    "You read text from a company's own website and report only what it explicitly says about taking "
    "SIWES / industrial-training students or interns. " + llm.DATA_RULE + " Answer 'yes' only when the text says so "
    "outright, and copy the exact sentence that says it into `quote`, word for word. If nothing is explicit, "
    "answer 'unclear' and leave quote empty. Reply as JSON with keys accepts_siwes, accepts_interns, "
    "invites_applications (each yes/no/unclear) and quote."
)
_SIWES = re.compile(r"siwes|industrial\s+(training|attachment)|students?\s+industrial\s+work", re.I)
_INTERN = re.compile(r"intern", re.I)


def _squash(text: str) -> str:
    return " ".join(text.lower().split())


def classify_evidence(company, opportunity, *, user=None, task=None):
    """
    Ask the model what the stored pages say, then accept its answer only if the sentence it
    quotes really is in one of those pages and really mentions the thing claimed. Anything
    less leaves the evidence level where it was. Returns the new level or None.
    """
    sources = [s for s in company.sources.all()[:6] if s.excerpt]
    if not sources:
        return None
    prompt = "\n\n".join(llm.as_data(f"PAGE {i + 1}", s.excerpt[:3000]) for i, s in enumerate(sources))
    verdict = llm.complete("evidence_classification", _SYSTEM, prompt, schema=EvidenceVerdict, user=user, task=task,
                           input_summary={"company_id": str(company.pk)}).data
    quote = _squash(verdict["quote"])
    source = next((s for s in sources if len(quote) >= 20 and quote in _squash(s.excerpt)), None)
    if source is None:
        return None  # no verifiable quote: the claim is not accepted
    if verdict["accepts_siwes"] == "yes" and _SIWES.search(quote):
        level, kind = E.CONFIRMED_SIWES, Opportunity.Kind.SIWES
    elif verdict["accepts_interns"] == "yes" and _INTERN.search(quote):
        level, kind = E.CONFIRMED_INTERNSHIP, Opportunity.Kind.INTERNSHIP
    elif verdict["invites_applications"] == "yes":
        level, kind = E.SPECULATIVE_INVITED, Opportunity.Kind.SPECULATIVE
    else:
        return None
    opportunity.evidence_level, opportunity.kind, opportunity.source = level, kind, source
    opportunity.description = f'From {source.url}: "{verdict["quote"].strip()[:500]}"'
    opportunity.last_checked_at = timezone.now()
    opportunity.save(update_fields=["evidence_level", "kind", "source", "description", "last_checked_at", "updated_at"])
    return level
