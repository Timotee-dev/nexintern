from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api

router = DefaultRouter()
router.register("accounts", api.EmailAccountViewSet, basename="email-account")

urlpatterns = [
    path("connect/", api.ConnectView.as_view(), name="email-connect"),
    path("callback/", api.CallbackView.as_view(), name="email-callback"),
    *router.urls,
]
