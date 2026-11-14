from rest_framework.routers import DefaultRouter

from django.urls import path

from . import portal
from .api import UniversityViewSet

router = DefaultRouter()
router.register("universities", UniversityViewSet, basename="university")
urlpatterns = [
    path("university/overview/", portal.OverviewView.as_view(), name="university-overview"),
    path("university/students/", portal.StudentsView.as_view(), name="university-students"),
    path("university/export.csv", portal.ExportView.as_view(), name="university-export"),
    path("university/placements/<uuid:offer_id>/verify/", portal.VerifyPlacementView.as_view(), name="university-verify"),
    path("university/students/<uuid:student_id>/acceptance-letter/", portal.AcceptanceLetterView.as_view(), name="university-letter"),
    *router.urls,
]
