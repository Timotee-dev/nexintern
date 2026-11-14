from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api, siwes

router = DefaultRouter()
router.register("students/me/skills", api.SkillViewSet, basename="student-skill")
router.register("students/me/experiences", api.ExperienceViewSet, basename="student-experience")
router.register("documents", api.DocumentViewSet, basename="document")
router.register("siwes/logbook", siwes.LogbookViewSet, basename="logbook")

urlpatterns = [
    path("students/me/", api.StudentMeView.as_view(), name="student-me"),
    path("students/me/complete-onboarding/", api.CompleteOnboardingView.as_view(), name="student-complete-onboarding"),
    path("siwes/", siwes.WorkspaceView.as_view(), name="siwes-workspace"),
    path("siwes/report-outline/", siwes.ReportOutlineView.as_view(), name="siwes-report"),
    path("siwes/defence-questions/", siwes.DefenceQuestionsView.as_view(), name="siwes-defence"),
    *router.urls,
]
