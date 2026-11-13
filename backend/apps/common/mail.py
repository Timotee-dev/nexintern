import json
import logging
import urllib.request
from email.utils import parseaddr

from django.conf import settings
from django.core import mail
from django.core.mail.backends.base import BaseEmailBackend

log = logging.getLogger("nexintern.mail")


def send_mail(to: str, subject: str, body: str) -> bool:
    """Send a transactional email. Never raises: a mail outage must not break sign-up or reset."""
    try:
        mail.send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [to])
        return True
    except Exception:
        log.exception("email send failed", extra={"subject": subject})
        return False


class BrevoEmailBackend(BaseEmailBackend):
    """Brevo transactional email over HTTPS (works where outbound SMTP is blocked)."""

    URL = "https://api.brevo.com/v3/smtp/email"

    def send_messages(self, email_messages):
        sent = 0
        for message in email_messages:
            name, address = parseaddr(message.from_email)
            payload = {
                "sender": {"email": address, **({"name": name} if name else {})},
                "to": [{"email": recipient} for recipient in message.to],
                "subject": message.subject,
                "textContent": message.body,
            }
            request = urllib.request.Request(
                self.URL, data=json.dumps(payload).encode(), method="POST",
                headers={"api-key": settings.BREVO_API_KEY, "content-type": "application/json", "accept": "application/json"},
            )
            try:
                with urllib.request.urlopen(request, timeout=15):
                    sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
        return sent
