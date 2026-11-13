"""
Gmail through Google's own OAuth and REST APIs. No passwords are ever seen or stored.

Scope is send-only (gmail.send) plus the account's email address. That is deliberate:
reading mail needs a scope Google classifies as restricted and audits separately, so reply
monitoring is a later, separate opt-in.

Tokens are stored encrypted (Fernet, TOKEN_ENCRYPTION_KEY) and wiped on disconnect.
"""
from __future__ import annotations

import base64
from datetime import timedelta
from email.message import EmailMessage as MimeMessage
from email.utils import make_msgid
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core import signing
from django.utils import timezone

from apps.agents.engine import OutcomeUnknown, PermanentError, RetryableError

from .models import EmailAccount

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"
SCOPES = ["openid", "email", "https://www.googleapis.com/auth/gmail.send"]
STATE_SALT = "nexintern.gmail-oauth"


class NotConfigured(Exception):
    pass


def configured() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


# --- token encryption ---------------------------------------------------------
def encrypt(value: str) -> str:
    return Fernet(settings.TOKEN_ENCRYPTION_KEY.encode()).encrypt(value.encode()).decode() if value else ""


def decrypt(value: str) -> str:
    if not value:
        return ""
    try:
        return Fernet(settings.TOKEN_ENCRYPTION_KEY.encode()).decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise PermanentError("Stored email credentials can no longer be read; reconnect the account.") from exc


# --- OAuth --------------------------------------------------------------------
def authorization_url(user) -> str:
    if not configured():
        raise NotConfigured()
    state = signing.dumps({"uid": str(user.pk)}, salt=STATE_SALT)
    return AUTH_URL + "?" + urlencode({
        "client_id": settings.GOOGLE_CLIENT_ID, "redirect_uri": settings.GOOGLE_REDIRECT_URI, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
    })


def user_id_from_state(state: str) -> str:
    return signing.loads(state, salt=STATE_SALT, max_age=600)["uid"]  # raises BadSignature when forged or stale


def _token_request(data: dict) -> dict:
    try:
        response = requests.post(TOKEN_URL, data={"client_id": settings.GOOGLE_CLIENT_ID, "client_secret": settings.GOOGLE_CLIENT_SECRET, **data}, timeout=20)
    except requests.RequestException as exc:
        raise RetryableError("Google could not be reached") from exc
    if response.status_code >= 500:
        raise RetryableError("Google is temporarily unavailable")
    if response.status_code != 200:
        raise PermanentError("Google rejected the authorization")
    return response.json()


def complete_connection(user, code: str) -> EmailAccount:
    tokens = _token_request({"code": code, "grant_type": "authorization_code", "redirect_uri": settings.GOOGLE_REDIRECT_URI})
    granted = tokens.get("scope", "").split()
    if "https://www.googleapis.com/auth/gmail.send" not in granted:
        raise PermanentError("Permission to send email was not granted")
    info = requests.get(USERINFO_URL, headers={"Authorization": f"Bearer {tokens['access_token']}"}, timeout=20)
    if info.status_code != 200 or not info.json().get("email"):
        raise PermanentError("Could not read the Google account's email address")
    account, _ = EmailAccount.objects.get_or_create(user=user, provider=EmailAccount.Provider.GMAIL, email_address=info.json()["email"].lower())
    account.access_token_encrypted = encrypt(tokens["access_token"])
    if tokens.get("refresh_token"):
        account.refresh_token_encrypted = encrypt(tokens["refresh_token"])
    account.token_expires_at = timezone.now() + timedelta(seconds=int(tokens.get("expires_in", 3600)) - 60)
    account.scopes, account.status = granted, EmailAccount.Status.CONNECTED
    account.save()
    return account


def disconnect(account: EmailAccount) -> None:
    token = decrypt(account.refresh_token_encrypted) or decrypt(account.access_token_encrypted)
    if token:
        try:
            requests.post(REVOKE_URL, params={"token": token}, timeout=20)  # best effort; we wipe our copy regardless
        except requests.RequestException:
            pass
    account.access_token_encrypted = account.refresh_token_encrypted = ""
    account.token_expires_at, account.status = None, EmailAccount.Status.REVOKED
    account.save()


def _access_token(account: EmailAccount, force_refresh=False) -> str:
    if account.status != EmailAccount.Status.CONNECTED:
        raise PermanentError("The email account is not connected")
    if not force_refresh and account.token_expires_at and account.token_expires_at > timezone.now():
        return decrypt(account.access_token_encrypted)
    refresh = decrypt(account.refresh_token_encrypted)
    if not refresh:
        _mark_broken(account)
        raise PermanentError("The email connection has expired; reconnect the account")
    try:
        tokens = _token_request({"refresh_token": refresh, "grant_type": "refresh_token"})
    except PermanentError:
        _mark_broken(account)  # access was revoked on Google's side
        raise PermanentError("Access to the email account was withdrawn; reconnect the account") from None
    account.access_token_encrypted = encrypt(tokens["access_token"])
    account.token_expires_at = timezone.now() + timedelta(seconds=int(tokens.get("expires_in", 3600)) - 60)
    account.save(update_fields=["access_token_encrypted", "token_expires_at", "updated_at"])
    return tokens["access_token"]


def _mark_broken(account):
    account.status = EmailAccount.Status.ERROR
    account.save(update_fields=["status", "updated_at"])


# --- sending ------------------------------------------------------------------
def build_message(sender: str, to: str, subject: str, body: str, attachments=()) -> tuple[str, str]:
    """Returns (base64url RFC 822 message, Message-ID). attachments: (filename, bytes, mime type)."""
    message = MimeMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message["Message-ID"] = make_msgid(domain="nexintern.mail")
    message.set_content(body)
    for filename, data, mime in attachments:
        maintype, _, subtype = mime.partition("/")
        message.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=filename)
    return base64.urlsafe_b64encode(message.as_bytes()).decode(), message["Message-ID"]


def send_message(account: EmailAccount, to: str, subject: str, body: str, attachments=()) -> dict:
    """
    Send one email. Call only from inside ctx.action(): a timeout raises OutcomeUnknown,
    because the message may have gone out, and the engine will then refuse to send again.
    """
    raw, message_id = build_message(account.email_address, to, subject, body, attachments)
    for attempt in (1, 2):
        token = _access_token(account, force_refresh=attempt == 2)
        try:
            response = requests.post(SEND_URL, json={"raw": raw}, headers={"Authorization": f"Bearer {token}"}, timeout=60)
        except requests.ConnectionError as exc:
            raise RetryableError("Gmail could not be reached") from exc  # never connected: nothing was sent
        except requests.RequestException as exc:
            raise OutcomeUnknown("Gmail did not answer; the message may or may not have been sent") from exc
        if response.status_code == 401 and attempt == 1:
            continue  # stale access token: refresh once and retry
        break
    if response.status_code == 200:
        data = response.json()
        return {"gmail_message_id": data.get("id", ""), "thread_id": data.get("threadId", ""), "rfc_message_id": message_id,
                "from": account.email_address, "to": to, "sent_at": timezone.now().isoformat()}
    if response.status_code == 429 or response.status_code >= 500:
        raise RetryableError(f"Gmail is temporarily unavailable ({response.status_code})")
    if response.status_code in (401, 403):
        _mark_broken(account)
        raise PermanentError("Gmail refused to send from this account; reconnect it")
    raise PermanentError(f"Gmail rejected the message ({response.status_code})")
