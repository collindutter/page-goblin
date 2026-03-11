"""URL configuration for project."""

from debug_toolbar.toolbar import debug_toolbar_urls
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from health_check.views import HealthCheckView

handler500 = "core.views.custom_500_view"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("__reload__/", include("django_browser_reload.urls")),
    path(
        "ht/",
        HealthCheckView.as_view(
            checks=[
                "health_check.checks.Cache",
                "health_check.checks.Database",
                "health_check.checks.Mail",
                "health_check.checks.Storage",
            ]
        ),
    ),
    path("", include("pwa.urls")),  # PWA manifest and service worker
    path("webpush/", include("webpush.urls")),  # Push notification subscription
    path("", include("core.urls")),
    path("accounts/", include("allauth.urls")),
    *static(settings.STATIC_URL, document_root=settings.STATIC_ROOT),
]

# Only serve media files via Django when using local filesystem storage
if settings.DEBUG and not getattr(settings, "USE_R2_STORAGE", False):
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

urlpatterns += debug_toolbar_urls()
