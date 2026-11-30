"""Book club consent and issuance policy for allauth's OAuth authorization server."""

from __future__ import annotations

import re
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from allauth.idp.oidc import app_settings
from allauth.idp.oidc.adapter import DefaultOIDCAdapter
from allauth.idp.oidc.forms import AuthorizationForm
from allauth.idp.oidc.internal.oauthlib.utils import get_validator_context
from allauth.idp.oidc.models import Client, Token
from allauth.idp.oidc.views import AuthorizationView, TokenView
from django import forms
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from core.models import BookClubMembership, MCPClubGrant

if TYPE_CHECKING:
    from uuid import UUID

    from django.http import HttpRequest, HttpResponse
    from django.utils.functional import Promise

SCOPES = {
    "club:read": "club:read — Read information about this club",
    "club:write": "club:write — Make changes your club role permits",
}
GRANT_TYPES = ("authorization_code", "refresh_token")
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def resource_url() -> str:
    """Return the one audience this server issues tokens for."""
    return f"{settings.MCP_PUBLIC_URL}/mcp"


def get_grant_club_id(token: Token) -> UUID | None:
    """Resolve a token through its original, still eligible club membership."""
    return (
        MCPClubGrant.objects.filter(
            pk=token.get_grant_id(),
            client_id=token.client_id,
            membership__user_id=token.user_id,
            membership__user__is_active=True,
            membership__user__is_demo=False,
            membership__book_club_id=F("book_club_id"),
        )
        .values_list("book_club_id", flat=True)
        .first()
    )


def _safe_redirect_uri(uri: str) -> bool:
    if not uri or not uri.isprintable() or any(c.isspace() or c in "*#\\" for c in uri):
        return False
    try:
        parsed = urlsplit(uri)
        _port = parsed.port  # Reject malformed ports before handing the URI to allauth.
    except ValueError:
        return False
    return bool(
        parsed.hostname
        and parsed.username is None
        and parsed.password is None
        and (parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS))
    )


def _registered_redirect(client: Client, uri: str) -> bool:
    if not _safe_redirect_uri(uri):
        return False
    if uri in client.get_redirect_uris():
        return True
    # RFC 8252 allows a native app to obtain a fresh loopback listener port.
    target = urlsplit(uri)
    if target.scheme != "http" or target.hostname not in {"127.0.0.1", "::1"}:
        return False
    for registered in client.get_redirect_uris():
        if _safe_redirect_uri(registered):
            other = urlsplit(registered)
            if other.hostname == target.hostname and target._replace(netloc=other.netloc) == other:
                return True
    return False


class PageGoblinOIDCAdapter(DefaultOIDCAdapter):
    """Allow only public code clients and Page Goblin's canonical MCP resource."""

    def get_issuer(self) -> str:
        """Use the configured origin, never an incoming Host header."""
        return f"{settings.MCP_PUBLIC_URL}/"

    def get_scope_choices(self) -> list[tuple[str, str | Promise]]:
        """Expose the same scope names during registration and consent."""
        return list(SCOPES.items())

    def get_dcr_default_scopes(self, **_kwargs: object) -> list[str]:
        """Make the club scopes available to clients which omit registration scope."""
        return list(SCOPES)

    def validate_resource_uris(self, *, uris: list[str], **_kwargs: object) -> None:
        """An omitted token-request resource inherits its grant's audience."""
        if uris and uris != [resource_url()]:
            msg = "Only the Page Goblin MCP resource is supported."
            raise ValidationError(msg)

    def validate_client_registration(
        self, *, client: Client, client_metadata: dict[str, Any], **_kwargs: object
    ) -> None:
        """Reject unsafe redirect metadata and grants that bypass browser consent."""
        if (
            client.type != Client.Type.PUBLIC
            or client.get_response_types() != ["code"]
            or "authorization_code" not in client.get_grant_types()
            or not set(client.get_grant_types()).issubset(GRANT_TYPES)
            or not all(_safe_redirect_uri(uri) for uri in client_metadata["redirect_uris"])
            or not all(_safe_redirect_uri(uri) for uri in client.get_post_logout_redirect_uris())
        ):
            msg = "Use a public authorization-code client with HTTPS or HTTP loopback redirect URIs."
            raise ValidationError(msg)
        client.skip_consent = False
        client.allow_uri_wildcards = False
        client.set_default_scopes(client.get_scopes())


@require_GET
def authorization_server_metadata(_request: HttpRequest) -> JsonResponse:
    """Publish only the OAuth endpoints and grant types enabled for this resource."""
    origin = settings.MCP_PUBLIC_URL
    metadata = {
        "issuer": PageGoblinOIDCAdapter().get_issuer(),
        "authorization_endpoint": origin + reverse("idp:oidc:authorization"),
        "token_endpoint": origin + reverse("idp:oidc:token"),
        "revocation_endpoint": origin + reverse("idp:oidc:revoke"),
        "response_types_supported": ["code"],
        "grant_types_supported": list(GRANT_TYPES),
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": list(SCOPES),
    }
    if app_settings.DCR_ENABLED:
        metadata["registration_endpoint"] = origin + reverse("idp:oidc:client_registration")
    return JsonResponse(metadata, headers={"Access-Control-Allow-Origin": "*"})


class _ClubMembershipChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj: BookClubMembership) -> str:
        return obj.book_club.name


class ClubConsentForm(AuthorizationForm):
    """Validate the selected club against the consenting user's current memberships."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        """Build the choices from live memberships, including on consent submission."""
        user = kwargs["user"]
        super().__init__(*args, **kwargs)
        self.fields["club_id"] = _ClubMembershipChoice(
            label="Book club",
            to_field_name="book_club_id",
            queryset=BookClubMembership.objects.filter(user=user, user__is_active=True, user__is_demo=False)
            .select_related("book_club")
            .order_by("book_club__name"),
            widget=forms.Select(attrs={"class": "pg-select"}),
        )


class ClubAuthorizationView(AuthorizationView):
    """Require an interactive, S256-protected grant for exactly one club."""

    template_name = "core/mcp_consent.html"
    form_class = ClubConsentForm

    def get(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        """Apply MCP policy before allauth enters its interactive authorization flow."""
        params = request.GET
        if params.get("response_type") != "code":
            return _error("unsupported_response_type")
        if params.get("code_challenge_method") != "S256" or not re.fullmatch(
            "[A-Za-z0-9_-]{43}", params.get("code_challenge", "")
        ):
            return _error("invalid_request", "S256 PKCE is required.")
        if params.get("resource") != resource_url():
            return _error("invalid_target")
        if not set(params.get("scope", "").split()).issubset(SCOPES):
            return _error("invalid_scope")
        client = Client.objects.filter(pk=params.get("client_id")).first()
        if (
            any(len(values) != 1 for _, values in params.lists())
            or "none" in params.get("prompt", "").split()
            or not client
            or not _registered_redirect(client, params.get("redirect_uri", ""))
        ):
            return _error("invalid_request", "An interactive request with a registered redirect URI is required.")
        return super().get(request, *args, **kwargs)

    def post(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        """Consent accepts only form fields; OAuth parameters come from signed state."""
        if "request" in request.POST and (
            request.GET or request.POST.keys() - {"request", "action", "scopes", "csrfmiddlewaretoken", "club_id"}
        ):
            return _error("invalid_request")
        return super().post(request, *args, **kwargs)

    def get_context_data(self, **kwargs: object) -> dict[str, Any]:
        """Show the validated callback alongside the registrant-supplied name."""
        return {**super().get_context_data(**kwargs), "redirect_uri": self._request_info["redirect_uri"]}

    def _skip_consent(self) -> HttpResponse:
        # Even a manually configured client must ask which club it may access.
        return self.render_to_response(self.get_context_data())

    @transaction.atomic
    def form_valid(self, form: AuthorizationForm) -> HttpResponse:
        """Persist the consent binding in the same transaction as the allauth code."""
        response = super().form_valid(form)
        grant_id = get_validator_context().grant_id
        if grant_id:
            membership = form.cleaned_data["club_id"]
            MCPClubGrant.objects.create(
                grant_id=grant_id,
                client_id=self._request_info["client_id"],
                membership=membership,
                book_club_id=membership.book_club_id,
            )
        elif response.status_code == HTTPStatus.FOUND:
            raise PermissionDenied
        return response


def _error(error: str, description: str = "") -> JsonResponse:
    data = {"error": error}
    if description:
        data["error_description"] = description
    return JsonResponse(data, status=HTTPStatus.BAD_REQUEST)


class ClubTokenView(TokenView):
    """Require a bound grant before allauth checks PKCE, exchanges or rotates tokens."""

    @transaction.atomic
    def post(self, request: HttpRequest) -> HttpResponse:
        """Lock the submitted credential so concurrent refreshes cannot both rotate it."""
        params = request.POST
        if request.GET or any(len(values) != 1 for _, values in params.lists()):
            return _error("invalid_request")
        grant_type = params.get("grant_type")
        if grant_type not in GRANT_TYPES:
            return _error("unsupported_grant_type")
        if "resource" in params and params["resource"] != resource_url():
            return _error("invalid_target")
        if grant_type == "authorization_code":
            token_type, value = Token.Type.AUTHORIZATION_CODE, params.get("code", "")
        else:
            token_type, value = Token.Type.REFRESH_TOKEN, params.get("refresh_token", "")
        token = Token.objects.select_for_update().filter(client_id=params.get("client_id")).lookup(token_type, value)
        if not token or token.get_resources() != [resource_url()] or get_grant_club_id(token) is None:
            return _error("invalid_grant")
        return super().post(request)
