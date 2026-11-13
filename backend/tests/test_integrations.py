from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.test import override_settings
from django.utils import timezone

from apps.integrations import gmail
from apps.integrations.models import EmailAccount

from .base import BaseTest

GOOGLE = {"GOOGLE_CLIENT_ID": "client-id", "GOOGLE_CLIENT_SECRET": "client-secret"}
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"


def google(token_response, email="ada.obi@gmail.com"):
    post = mock.Mock(return_value=mock.Mock(status_code=200, json=lambda: token_response))
    get = mock.Mock(return_value=mock.Mock(status_code=200, json=lambda: {"email": email}))
    return mock.patch.multiple(gmail.requests, post=post, get=get), post


class GmailConnectionTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.user = self.make_user()
        self.api = self.client_for(self.user)

    def test_not_configured_is_reported_plainly(self):
        self.assertEqual(self.api.get("/api/v1/email/connect/").status_code, 503)

    @override_settings(**GOOGLE)
    def test_connect_stores_only_encrypted_tokens(self):
        url = self.api.get("/api/v1/email/connect/").data["authorization_url"]
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["scope"], [f"openid email {SEND_SCOPE}"])  # send-only: no permission to read mail
        self.assertEqual(query["access_type"], ["offline"])
        state = query["state"][0]

        from rest_framework.test import APIClient
        browser = APIClient()  # Google redirects the browser: no API token on this request
        self.assertIn("error=invalid_state", browser.get("/api/v1/email/callback/?code=abc&state=forged")["Location"])
        self.assertIn("error=denied", browser.get(f"/api/v1/email/callback/?error=access_denied&state={state}")["Location"])

        patcher, _ = google({"access_token": "ACCESS-SECRET", "refresh_token": "REFRESH-SECRET", "expires_in": 3600, "scope": f"openid email {SEND_SCOPE}"})
        with patcher:
            done = browser.get(f"/api/v1/email/callback/?code=abc&state={state}")
        self.assertIn("connected=1", done["Location"])
        account = EmailAccount.objects.get()
        self.assertEqual((account.user, account.email_address, account.status), (self.user, "ada.obi@gmail.com", "CONNECTED"))
        stored = account.access_token_encrypted + account.refresh_token_encrypted
        self.assertNotIn("SECRET", stored)
        self.assertEqual(gmail.decrypt(account.refresh_token_encrypted), "REFRESH-SECRET")
        listed = self.api.get("/api/v1/email/accounts/").data
        self.assertEqual(listed[0]["email_address"], "ada.obi@gmail.com")
        self.assertNotIn("SECRET", str(listed))
        self.assertFalse([k for k in listed[0] if "token" in k])

    @override_settings(**GOOGLE)
    def test_connection_without_send_permission_is_refused(self):
        state = parse_qs(urlsplit(self.api.get("/api/v1/email/connect/").data["authorization_url"]).query)["state"][0]
        patcher, _ = google({"access_token": "a", "expires_in": 3600, "scope": "openid email"})
        from rest_framework.test import APIClient
        with patcher:
            res = APIClient().get(f"/api/v1/email/callback/?code=abc&state={state}")
        self.assertIn("error=failed", res["Location"])
        self.assertEqual(EmailAccount.objects.count(), 0)

    def account(self, **fields):
        defaults = {"user": self.user, "provider": "GMAIL", "email_address": "ada.obi@gmail.com", "status": "CONNECTED",
                    "access_token_encrypted": gmail.encrypt("old-access"), "refresh_token_encrypted": gmail.encrypt("refresh"),
                    "token_expires_at": timezone.now() + timezone.timedelta(hours=1)}
        return EmailAccount.objects.create(**{**defaults, **fields})

    def test_disconnect_revokes_and_wipes(self):
        account = self.account()
        other = self.client_for(self.make_user("bola@example.com"))
        self.assertEqual(other.post(f"/api/v1/email/accounts/{account.pk}/disconnect/").status_code, 404)
        with mock.patch.object(gmail.requests, "post") as post:
            self.assertEqual(self.api.post(f"/api/v1/email/accounts/{account.pk}/disconnect/").status_code, 200)
        self.assertEqual(post.call_args.args[0], gmail.REVOKE_URL)
        account.refresh_from_db()
        self.assertEqual((account.status, account.access_token_encrypted, account.refresh_token_encrypted), ("REVOKED", "", ""))
        self.assertEqual(self.api.get("/api/v1/email/accounts/").data, [])

    @override_settings(**GOOGLE)
    def test_expired_access_token_is_refreshed_and_revoked_access_is_noticed(self):
        account = self.account(token_expires_at=timezone.now() - timezone.timedelta(minutes=1))
        patcher, post = google({"access_token": "new-access", "expires_in": 3600})
        with patcher:
            self.assertEqual(gmail._access_token(account), "new-access")
        self.assertEqual(post.call_args.kwargs["data"]["grant_type"], "refresh_token")
        account.refresh_from_db()
        self.assertEqual(gmail.decrypt(account.access_token_encrypted), "new-access")

        account.token_expires_at = timezone.now() - timezone.timedelta(minutes=1)
        account.save()
        with mock.patch.object(gmail.requests, "post", return_value=mock.Mock(status_code=400, json=lambda: {"error": "invalid_grant"})):
            with self.assertRaises(gmail.PermanentError):
                gmail._access_token(account)
        account.refresh_from_db()
        self.assertEqual(account.status, "ERROR")

    def test_message_carries_attachments(self):
        import base64
        import email
        import email.policy
        raw, message_id = gmail.build_message("a@x.com", "b@y.com", "Hello", "Body text", [("cv.pdf", b"%PDF-1.4", "application/pdf")])
        message = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=email.policy.default)
        self.assertEqual((message["To"], message["Message-ID"]), ("b@y.com", message_id))
        self.assertEqual([p.get_filename() for p in message.iter_attachments()], ["cv.pdf"])


class NotificationTests(BaseTest):
    def test_inbox_and_preferences(self):
        from apps.notifications.models import NotificationKind, notify
        user, other = self.make_user(), self.make_user("bola@example.com")
        api = self.client_for(user)
        first = notify(user, NotificationKind.OFFER, "You have an offer")
        notify(user, NotificationKind.TASK_COMPLETED, "Task finished")
        theirs = notify(other, NotificationKind.OFFER, "Not yours")
        base = "/api/v1/notifications/"
        self.assertEqual(api.get(base).data["count"], 2)
        self.assertEqual(api.get(f"{base}unread-count/").data, {"unread": 2})
        self.assertIsNotNone(api.post(f"{base}{first.pk}/read/").data["read_at"])
        self.assertEqual(api.post(f"{base}{theirs.pk}/read/").status_code, 404)
        self.assertEqual(api.get(f"{base}?unread=true").data["count"], 1)
        self.assertEqual(api.post(f"{base}read-all/").data, {"marked_read": 1})
        theirs.refresh_from_db()
        self.assertIsNone(theirs.read_at)

        saved = api.put(f"{base}preferences/", [{"kind": "TASK_COMPLETED", "in_app": False}], format="json")
        self.assertEqual(saved.status_code, 200)
        self.assertFalse(next(p for p in saved.data if p["kind"] == "TASK_COMPLETED")["in_app"])
        self.assertIsNone(notify(user, NotificationKind.TASK_COMPLETED, "muted"))
        self.assertIsNotNone(notify(user, NotificationKind.OFFER, "still on"))
        self.assertEqual(api.put(f"{base}preferences/", [{"kind": "NOPE"}], format="json").status_code, 400)
