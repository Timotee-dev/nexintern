"""
Check that an email address can receive mail before anyone writes to it. No outside service is used.

1. Syntax, then DNS: the domain must exist and accept mail (MX records).
2. A mailbox check, the same way a mail server would: connect to the domain's mail server, say who we are, name
   the address as a recipient and read the reply, without sending any message. "No such user" means INVALID.
   A second made-up address at the same domain is tried too: if that is also accepted, the server accepts
   everything ("catch-all") so the answer proves nothing and the address is only RISKY.
Some hosts block outgoing port 25. When no mail server can be reached at all, we say so once, stop trying for an
hour, and fall back to the DNS check alone (RISKY: domain fine, mailbox not confirmed).
Results are stored on the contact and reused for EMAIL_CHECK_FRESH_DAYS. INVALID addresses are never used.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta

import secrets
import smtplib
import socket

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .models import CompanyContact

log = logging.getLogger(__name__)
Check = CompanyContact.Check
SYNTAX = re.compile(r"^[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24}$", re.I)
PORT25_KEY = "emailcheck:port25_blocked"


def domain_accepts_mail(domain: str) -> bool | None:
    """True/False when DNS gives a clear answer, None when it could not be asked (so we do not judge)."""
    import dns.exception
    import dns.resolver
    try:
        dns.resolver.resolve(domain, "MX", lifetime=6)
        return True
    except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN, dns.resolver.NoNameservers):
        try:  # no MX record: a mail server may still sit on the domain's own address
            dns.resolver.resolve(domain, "A", lifetime=6)
            return True
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN, dns.resolver.NoNameservers):
            return False
        except dns.exception.DNSException:
            return None
    except (dns.exception.DNSException, OSError):
        return None


def mail_servers(domain: str) -> list[str]:
    import dns.exception
    import dns.resolver
    try:
        answers = sorted(dns.resolver.resolve(domain, "MX", lifetime=6), key=lambda r: r.preference)
        return [str(r.exchange).rstrip(".") for r in answers if str(r.exchange).rstrip(".")][:3]
    except dns.exception.DNSException:
        return [domain]


def _rcpt(server, address):
    """The server's reply code to 'may I send to this address?', or None if it could not be asked."""
    helo = settings.EMAIL_CHECK_HELO
    try:
        with smtplib.SMTP(timeout=settings.EMAIL_CHECK_TIMEOUT) as smtp:
            smtp.connect(server, 25)
            smtp.ehlo_or_helo_if_needed()
            smtp.mail(f"check@{helo}")
            code, _ = smtp.rcpt(address)
            probe = f"{secrets.token_hex(8)}@{address.rsplit('@', 1)[1]}"
            fake, _ = smtp.rcpt(probe)  # a made-up address: accepted means the server accepts everything
            try:
                smtp.rset()
            except smtplib.SMTPException:
                pass
            return code, fake
    except (OSError, smtplib.SMTPException, socket.timeout):
        return None


def smtp_check(address: str):
    """(status, detail) from the mail server, or None when no server could be asked."""
    if cache.get(PORT25_KEY):
        return None
    reached = False
    for server in mail_servers(address.rsplit("@", 1)[1]):
        answer = _rcpt(server, address)
        if answer is None:
            continue
        reached = True
        code, fake = answer
        if 200 <= code < 300:
            if 200 <= fake < 300:
                return Check.RISKY, "server accepts any address"
            return Check.VALID, "mailbox exists"
        if code in (550, 551, 553, 554, 501):
            return Check.INVALID, "mailbox does not exist"
        return Check.RISKY, f"server said {code}"  # greylisting, full mailbox, policy block: not proof either way
    if not reached:
        cache.set(PORT25_KEY, True, 3600)  # probably blocked from here; do not waste time on the rest
    return None


def check_address(address: str) -> tuple[str, str]:
    address = address.strip().lower()
    if not SYNTAX.match(address):
        return Check.INVALID, "not a valid address"
    domain = address.rsplit("@", 1)[1]
    accepts = domain_accepts_mail(domain)
    if accepts is False:
        return Check.INVALID, "domain does not accept mail"
    if settings.EMAIL_CHECK_SMTP and accepts is not None:
        verdict = smtp_check(address)
        if verdict is not None:
            return verdict
    return (Check.RISKY, "domain accepts mail; mailbox not confirmed") if accepts else (Check.UNCHECKED, "could not be checked")


def verify_contact(contact: CompanyContact, *, force=False) -> str:
    """Check one stored email contact (once per CHECK_FRESH_DAYS) and save the answer."""
    if contact.kind != CompanyContact.Kind.EMAIL or not settings.EMAIL_CHECK_ENABLED:
        return contact.check_status
    fresh = contact.checked_at and contact.checked_at > timezone.now() - timedelta(days=settings.EMAIL_CHECK_FRESH_DAYS)
    if fresh and not force and contact.check_status != Check.UNCHECKED:
        return contact.check_status
    status, detail = check_address(contact.value)
    contact.check_status, contact.check_detail, contact.checked_at = status, detail[:120], timezone.now()
    contact.save(update_fields=["check_status", "check_detail", "checked_at", "updated_at"])
    return status


def verify_company(company, budget: int) -> int:
    """Check the addresses we would actually write to (best boxes first). Returns how much of the budget was used."""
    from apps.opportunities.services import rank_contacts
    used = 0
    emails = [c for c in company.contacts.filter(kind=CompanyContact.Kind.EMAIL)]
    for contact in rank_contacts(emails)[:3]:
        if used >= budget:
            break
        before = (contact.check_status, contact.checked_at)
        verify_contact(contact)
        if (contact.check_status, contact.checked_at) != before:
            used += 1
    return used
