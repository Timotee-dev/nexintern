from django.urls import path
from rest_framework.routers import DefaultRouter

from . import api

router = DefaultRouter()
router.register("admin/tasks", api.AdminTaskViewSet, basename="admin-task")
router.register("admin/institutions", api.InstitutionViewSet, basename="admin-institution")

urlpatterns = [
    path("admin/overview/", api.OverviewView.as_view(), name="admin-overview"),
    path("admin/university-admins/", api.UniversityAdminView.as_view(), name="admin-university-admins"),
    path("admin/audit-log/", api.AuditLogView.as_view(), name="admin-audit-log"),
    *router.urls,
]
