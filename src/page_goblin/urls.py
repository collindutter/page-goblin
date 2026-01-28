"""URL configuration for project."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

handler500 = "core.views.custom_500_view"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("__reload__/", include("django_browser_reload.urls")),
    path("ht/", include("health_check.urls")),
    path("", include("pwa.urls")),  # PWA manifest and service worker
    path("webpush/", include("webpush.urls")),  # Push notification subscription
    path("", include("core.urls")),
    path("accounts/", include("allauth.urls")),
    *static(settings.STATIC_URL, document_root=settings.STATIC_ROOT),
]

# Only serve media files via Django when using local filesystem storage
if settings.DEBUG and not getattr(settings, "USE_R2_STORAGE", False):
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
