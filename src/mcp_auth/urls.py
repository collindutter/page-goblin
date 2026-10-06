"""Expose only the allauth endpoints secured by the MCP lifecycle wrappers."""

from django.urls import path

from mcp_auth import views

app_name = "oidc"
urlpatterns = [
    path("identity/o/device", views.unavailable, name="device_code"),
    path("identity/o/logout", views.unavailable, name="logout"),
    path("identity/o/api/userinfo", views.unavailable, name="userinfo"),
    path(".well-known/openid-configuration", views.Configuration.as_view(), name="configuration"),
    path(".well-known/oauth-authorization-server", views.Configuration.as_view(), name="oauth_configuration"),
    path(".well-known/jwks.json", views.Jwks.as_view(), name="jwks"),
    path("identity/o/authorize", views.Authorization.as_view(), name="authorization"),
    path("identity/o/api/token", views.Exchange.as_view(), name="token"),
    path("identity/o/api/revoke", views.Revocation.as_view(), name="revoke"),
]
