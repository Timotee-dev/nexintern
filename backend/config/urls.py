from django.contrib import admin
from django.conf import settings
from django.http import FileResponse, HttpResponse
from django.urls import include, path, re_path
from django.views.static import serve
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
    path("", include("apps.console.urls")),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]



def webapp(request, *args, **kwargs):
    """The web app (plain HTML/CSS/JS in backend/webapp). Every non-API path returns it; its own router takes over."""
    index = settings.WEBAPP_DIR / "index.html"
    if not index.exists():
        return HttpResponse("NEXINTERN API is running. The web app files are missing (backend/webapp).", content_type="text/plain")
    response = FileResponse(index.open("rb"), content_type="text/html")
    response["Cache-Control"] = "no-cache"
    return response


def asset(request, path):
    """Web app files. `no-cache` makes the browser check for a newer copy every time, so an update shows at once."""
    response = serve(request, path, document_root=settings.WEBAPP_DIR / "assets")
    response["Cache-Control"] = "no-cache"
    return response


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include(v1)),
    re_path(r"^assets/(?P<path>.*)$", asset),
    re_path(r"^(?!api/|admin/|assets/).*$", webapp),
]
