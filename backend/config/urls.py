from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.common.api import HealthView

v1 = [
    path("health/", HealthView.as_view(), name="health"),
    path("auth/", include("apps.accounts.urls")),
    path("", include("apps.agents.urls")),
    path("", include("apps.students.urls")),
    path("", include("apps.universities.urls")),
    path("", include("apps.companies.urls")),
    path("", include("apps.applications.urls")),
    path("", include("apps.employers.urls")),
    path("", include("apps.notifications.urls")),
    path("email/", include("apps.integrations.urls")),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include(v1)),
]
