from rest_framework.routers import DefaultRouter

from .api import ApprovalViewSet, TaskViewSet

router = DefaultRouter()
router.register("agents/tasks", TaskViewSet, basename="agent-task")
router.register("approvals", ApprovalViewSet, basename="approval")
urlpatterns = router.urls
