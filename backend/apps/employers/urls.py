from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api

router = DefaultRouter()
router.register("employers/opportunities", api.EmployerOpportunityViewSet, basename="employer-opportunity")
router.register("employers/applicants", api.ApplicantViewSet, basename="employer-applicant")
router.register("admin/employers", api.PendingEmployerViewSet, basename="admin-employer")

urlpatterns = [
    path("employers/organization/", api.OrganizationView.as_view(), name="employer-organization"),
    *router.urls,
]
