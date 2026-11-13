from rest_framework.routers import DefaultRouter

from .api import CompanyViewSet, OpportunityViewSet

router = DefaultRouter()
router.register("companies", CompanyViewSet, basename="company")
router.register("opportunities", OpportunityViewSet, basename="opportunity")
urlpatterns = router.urls
