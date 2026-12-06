from rest_framework.routers import DefaultRouter

from django.urls import path

from .api import ApprovalViewSet, AutoSearchView, TaskViewSet

router = DefaultRouter()
router.register("agents/tasks", TaskViewSet, basename="agent-task")
router.register("approvals", ApprovalViewSet, basename="approval")
urlpatterns = [path("agents/auto-search/", AutoSearchView.as_view(), name="auto-search"), *router.urls]
