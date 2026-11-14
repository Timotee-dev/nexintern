from apps.accounts.models import Role, User
from apps.audit.models import AuditLog
from rest_framework.test import APIClient

from .base import BaseTest

REGISTER = "/api/v1/auth/register/"
LOGIN = "/api/v1/auth/login/"
ME = "/api/v1/auth/me/"
GOOD = {"email": "Ada@Example.com", "password": "correct-horse-battery", "full_name": "Ada Obi", "accept_terms": True}


class AuthTests(BaseTest):
    def setUp(self):
        super().setUp()
        self.api = APIClient()

    def test_student_registration_creates_profile_and_tokens(self):
        res = self.api.post(REGISTER, GOOD, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        user = User.objects.get(email="ada@example.com")  # stored lower-case
        self.assertEqual(user.role, Role.STUDENT)
        self.assertTrue(hasattr(user, "student_profile"))
        self.assertTrue(user.student_profile.preference)
        self.assertNotEqual(user.password, GOOD["password"])  # hashed
        self.assertIn("access", res.data)
        self.assertTrue(AuditLog.objects.filter(action="auth.register", actor=user).exists())

    def test_cannot_self_register_as_admin(self):
        for role in (Role.PLATFORM_ADMIN, Role.SUPERADMIN, Role.UNIVERSITY_ADMIN):
            res = self.api.post(REGISTER, {**GOOD, "role": role}, format="json")
            self.assertEqual(res.status_code, 400)
        self.assertEqual(User.objects.count(), 0)

    def test_duplicate_email_is_case_insensitive(self):
        self.api.post(REGISTER, GOOD, format="json")
        res = self.api.post(REGISTER, {**GOOD, "email": "ADA@example.com"}, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.data["error"]["code"], "validation_error")

    def test_weak_password_rejected(self):
        res = self.api.post(REGISTER, {**GOOD, "password": "12345678"}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_login_and_me(self):
        self.api.post(REGISTER, GOOD, format="json")
        res = self.api.post(LOGIN, {"email": "ADA@example.com", "password": GOOD["password"]}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self.api.get(ME).status_code, 401)
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")
        me = self.api.get(ME)
        self.assertEqual(me.data["email"], "ada@example.com")
        # role is read-only: a user cannot promote themselves
        self.api.patch(ME, {"role": Role.SUPERADMIN, "full_name": "Ada O."}, format="json")
        user = User.objects.get(email="ada@example.com")
        self.assertEqual((user.role, user.full_name), (Role.STUDENT, "Ada O."))

    def test_wrong_password_and_error_shape(self):
        self.api.post(REGISTER, GOOD, format="json")
        res = self.api.post(LOGIN, {"email": GOOD["email"], "password": "nope"}, format="json")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(set(res.data["error"]), {"code", "message", "details"})

    def test_health(self):
        res = self.api.get("/api/v1/health/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["checks"]["database"], "ok")
