from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api

router = DefaultRouter()
router.register("students/me/skills", api.SkillViewSet, basename="student-skill")
router.register("students/me/experiences", api.ExperienceViewSet, basename="student-experience")
router.register("documents", api.DocumentViewSet, basename="document")

urlpatterns = [
    path("students/me/", api.StudentMeView.as_view(), name="student-me"),
    path("students/me/complete-onboarding/", api.CompleteOnboardingView.as_view(), name="student-complete-onboarding"),
    *router.urls,
]
