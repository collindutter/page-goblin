"""Expose only the OAuth endpoints needed for the Page Goblin MCP server."""

from allauth.idp.oidc import app_settings, views
from django.urls import include, path

from core.mcp_oauth import ClubAuthorizationView, ClubTokenView, authorization_server_metadata

app_name = "idp"

_oidc_routes = [
    path(".well-known/oauth-authorization-server", authorization_server_metadata, name="configuration"),
    path("identity/o/authorize", ClubAuthorizationView.as_view(), name="authorization"),
    path("identity/o/api/token", ClubTokenView.as_view(), name="token"),
    path("identity/o/api/revoke", views.revoke, name="revoke"),
]
if app_settings.DCR_ENABLED:
    _oidc_routes.append(path("identity/o/api/clients", views.client_registration, name="client_registration"))

urlpatterns = [path("", include((_oidc_routes, "oidc")))]
