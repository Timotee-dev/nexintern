from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api

router = DefaultRouter()
router.register("notifications", api.NotificationViewSet, basename="notification")

urlpatterns = [
    path("notifications/preferences/", api.PreferencesView.as_view(), name="notification-preferences"),
    *router.urls,
]
