"""API URL configuration."""

from django.urls import URLPattern, URLResolver, path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

urlpatterns: list[URLPattern | URLResolver] = [
    # Auth - JWT token endpoints
    path("auth/login/", TokenObtainPairView.as_view(), name="api_token_obtain"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="api_token_refresh"),
]
