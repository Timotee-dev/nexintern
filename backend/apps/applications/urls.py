from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api

router = DefaultRouter()
router.register("applications", api.ApplicationViewSet, basename="application")

urlpatterns = [
    path("matches/", api.MatchesView.as_view(), name="matches"),
    path("students/me/cv.pdf", api.GeneratedCvView.as_view(), name="generated-cv"),
    *router.urls,
]
