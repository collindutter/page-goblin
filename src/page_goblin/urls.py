"""URL configuration for project."""

from debug_toolbar.toolbar import debug_toolbar_urls
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from health_check.views import HealthCheckView

from core.views.api import version_view
from core.views.home import save_push_subscription_view

handler500 = "core.views.custom_500_view"

urlpatterns = [
    path("", include("core.mcp_oauth_urls")),
    path("admin/", admin.site.urls),
    path("__reload__/", include("django_browser_reload.urls")),
    path(
        "ht/",
        HealthCheckView.as_view(
            checks=[
                "health_check.Cache",
                "health_check.Database",
                "health_check.Mail",
                "health_check.Storage",
            ]
        ),
    ),
    path("ht/version/", version_view, name="version"),
    path("", include("pwa.urls")),  # PWA manifest and service worker
    # Ours first: django-webpush's own save adds a second row for a device it already has.
    path("webpush/save_information", save_push_subscription_view, name="save_push_subscription"),
    path("webpush/", include("webpush.urls")),  # Push notification subscription
    path("", include("core.urls")),
    path("accounts/", include("allauth.urls")),
    *static(settings.STATIC_URL, document_root=settings.STATIC_ROOT),
]

# Only serve media files via Django when using local filesystem storage
if settings.DEBUG and not getattr(settings, "USE_R2_STORAGE", False):
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

urlpatterns += debug_toolbar_urls()
