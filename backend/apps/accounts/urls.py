from django.urls import path

from . import api

urlpatterns = [
    path("register/", api.RegisterView.as_view(), name="auth-register"),
    path("login/", api.LoginView.as_view(), name="auth-login"),
    path("refresh/", api.RefreshView.as_view(), name="auth-refresh"),
    path("me/", api.MeView.as_view(), name="auth-me"),
    path("verify-email/request/", api.VerifyEmailRequestView.as_view(), name="auth-verify-request"),
    path("verify-email/confirm/", api.VerifyEmailConfirmView.as_view(), name="auth-verify-confirm"),
    path("password-reset/request/", api.PasswordResetRequestView.as_view(), name="auth-reset-request"),
    path("password-reset/confirm/", api.PasswordResetConfirmView.as_view(), name="auth-reset-confirm"),
]
