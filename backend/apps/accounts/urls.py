from django.urls import path

from . import api

urlpatterns = [
    path("register/", api.RegisterView.as_view(), name="auth-register"),
    path("login/", api.LoginView.as_view(), name="auth-login"),
    path("refresh/", api.RefreshView.as_view(), name="auth-refresh"),
    path("me/", api.MeView.as_view(), name="auth-me"),
    path("me/export/", api.DataExportView.as_view(), name="auth-export"),
    path("me/delete/", api.DeleteAccountView.as_view(), name="auth-delete"),
    path("verify-email/request/", api.VerifyEmailRequestView.as_view(), name="auth-verify-request"),
    path("verify-email/confirm/", api.VerifyEmailConfirmView.as_view(), name="auth-verify-confirm"),
    path("password-reset/request/", api.PasswordResetRequestView.as_view(), name="auth-reset-request"),
    path("password-reset/confirm/", api.PasswordResetConfirmView.as_view(), name="auth-reset-confirm"),
]
