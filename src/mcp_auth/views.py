"""Narrow lifecycle wrappers; allauth remains responsible for OAuth and PKCE."""

import json
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

from allauth.idp.oidc import app_settings
from allauth.idp.oidc.adapter import get_adapter
from allauth.idp.oidc.models import Client, Token
from allauth.idp.oidc.views import AuthorizationView, ConfigurationView, JwksView, RevokeView, TokenView
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.signing import BadSignature, Signer
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseBase, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from mcp_auth.adapter import exact_redirect_allowed, is_mcp_client
from mcp_auth.config import READ_SCOPE, SCOPES, get_oauth_config
from mcp_auth.forms import ConsentForm, DisconnectForm
from mcp_auth.models import Credential, Grant

if TYPE_CHECKING:
    from allauth.idp.oidc.forms import AuthorizationForm


def oauth_error(error: str, status: int = 400) -> JsonResponse:
    """Return a protocol error without leaking credential existence."""
    response = JsonResponse({"error": error}, status=status)
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response


@method_decorator(sensitive_post_parameters(), name="dispatch")
@method_decorator(csrf_exempt, name="dispatch")
class ConfiguredProvider(View):
    """Missing secrets disable only the provider, never the normal website."""

    def dispatch(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponseBase:
        """Gate all exposed allauth endpoints on canonical configuration."""
        if get_oauth_config() is None:
            return oauth_error("temporarily_unavailable", 503)
        response = super().dispatch(request, *args, **kwargs)
        if not isinstance(self, (Configuration, Jwks)) or response.status_code >= HTTPStatus.BAD_REQUEST:
            response["Cache-Control"] = "no-store"
            response["Pragma"] = "no-cache"
        return response


class Configuration(ConfiguredProvider, ConfigurationView):
    """Canonical allauth discovery."""


class Jwks(ConfiguredProvider, JwksView):
    """Allauth public signing keys."""


class Authorization(ConfiguredProvider, AuthorizationView):
    """User-bound, expiring consent with an immutable per-code approval."""

    form_class = ConsentForm
    template_name = "mcp_auth/consent.html"

    def get(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        """Prevent bypass via silent authorization or unsafe client settings."""
        if request.user.is_authenticated and (not request.user.is_active or request.user.is_demo):
            raise PermissionDenied
        client = Client.objects.filter(pk=request.GET.get("client_id", "")).first()
        if not is_mcp_client(client):
            return oauth_error("unauthorized_client")
        if client is None or not exact_redirect_allowed(client, request.GET.get("redirect_uri", "")):
            return oauth_error("invalid_request")
        config = get_oauth_config()
        if config is None or request.GET.getlist("resource") != [config.resource]:
            return oauth_error("invalid_target")
        if (
            request.GET.get("response_type") != "code"
            or request.GET.get("code_challenge_method") != "S256"
            or not request.GET.get("code_challenge")
            or request.GET.get("prompt", "consent") not in {"consent", "login"}
        ):
            return oauth_error("invalid_request")
        return super().get(request, *args, **kwargs)

    def get_initial(self) -> dict[str, Any]:
        """Bind allauth's signed authorization request to this user and time."""
        self._request_info["consent_user"] = str(self.request.user.pk)
        self._request_info["consent_expires"] = (timezone.now() + timedelta(minutes=10)).timestamp()
        return super().get_initial()

    def post(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        """Reject copied consent requests from another browser identity."""
        if not request.user.is_authenticated:
            return redirect("account_login")
        if not request.user.is_active or request.user.is_demo:
            raise PermissionDenied
        try:
            _, info = Signer().unsign_object(request.POST.get("request", ""))
            if (
                info.get("consent_user") != str(request.user.pk)
                or info.get("consent_expires", 0) <= timezone.now().timestamp()
            ):
                raise PermissionDenied
        except (BadSignature, ValueError, TypeError) as exc:
            raise PermissionDenied from exc
        client = Client.objects.filter(pk=info.get("client_id", "")).first()
        config = get_oauth_config()
        if (
            not is_mcp_client(client)
            or client is None
            or not exact_redirect_allowed(client, info.get("redirect_uri", ""))
            or config is None
            or info.get("resources") != [config.resource]
        ):
            return oauth_error("invalid_request")
        return super().post(request, *args, **kwargs)

    @transaction.atomic
    def form_valid(self, form: AuthorizationForm) -> HttpResponse:
        """Bind the newly emitted allauth code to exactly this approval."""
        response = super().form_valid(form)
        codes = parse_qs(urlsplit(response.get("Location", "")).query).get("code", [])
        if response.status_code == HTTPStatus.FOUND and len(codes) == 1:
            grant = Grant.objects.create(
                user=self.request.user,
                client_id=self._request_info["client_id"],
                club_ids=[str(club.pk) for club in form.cleaned_data["clubs"]],
                scopes=form.cleaned_data["scopes"],
                resource=self._request_info["resources"][0],
            )
            Credential.objects.create(
                grant=grant,
                kind=Token.Type.AUTHORIZATION_CODE,
                hash=get_adapter().hash_token(codes[0]),
                expires_at=timezone.now() + timedelta(seconds=app_settings.AUTHORIZATION_CODE_EXPIRES_IN),
            )
        return response


class Exchange(ConfiguredProvider, TokenView):
    """Serialize allauth exchanges; preserve the rotated refresh family history."""

    @transaction.atomic
    def post(self, request: HttpRequest) -> HttpResponse:
        """Fail closed before allauth and attach immutable approval after minting."""
        kind = {"authorization_code": Token.Type.AUTHORIZATION_CODE, "refresh_token": Token.Type.REFRESH_TOKEN}.get(
            request.POST.get("grant_type", "")
        )
        if kind is None:
            return oauth_error("unsupported_grant_type")
        config = get_oauth_config()
        if config is None or request.POST.getlist("resource") != [config.resource]:
            return oauth_error("invalid_target")
        client = Client.objects.filter(pk=request.POST.get("client_id", "")).first()
        if not is_mcp_client(client):
            return oauth_error("invalid_client", 401)
        value = request.POST.get("code" if kind == Token.Type.AUTHORIZATION_CODE else "refresh_token", "")
        credential = Credential.objects.filter(
            hash=get_adapter().hash_token(value), kind=kind, grant__client=client
        ).first()
        if credential is None:
            return oauth_error("invalid_grant")
        grant = Grant.objects.select_for_update().select_related("user").get(pk=credential.grant_id)
        error = self._approval_error(request, grant, config.resource)
        if error:
            return oauth_error(error)
        return self._exchange(request, credential, grant, kind)

    def _approval_error(self, request: HttpRequest, grant: Grant, resource: str) -> str | None:
        """Reject changed audience, identity or wider requested scopes."""
        if grant.revoked_at or not grant.user.is_active or grant.user.is_demo or grant.resource != resource:
            return "invalid_grant"
        scopes = request.POST.get("scope")
        if scopes is not None and (READ_SCOPE not in scopes.split() or not set(scopes.split()).issubset(grant.scopes)):
            return "invalid_scope"
        return None

    def _exchange(self, request: HttpRequest, credential: Credential, grant: Grant, kind: str) -> HttpResponse:
        """Consume once with a conditional write, then delegate protocol handling."""
        consumed = Credential.objects.filter(
            pk=credential.pk, consumed_at__isnull=True, expires_at__gt=timezone.now()
        ).update(consumed_at=timezone.now())
        if not consumed:
            if (
                kind == Token.Type.REFRESH_TOKEN
                or Credential.objects.filter(pk=credential.pk, consumed_at__isnull=False).exists()
            ):
                grant.revoke()
            return oauth_error("invalid_grant")
        # Roll back allauth writes on any unsuccessful response, including PKCE errors.
        with transaction.atomic():
            response = super().post(request)
            if response.status_code != HTTPStatus.OK:
                transaction.set_rollback(True)
        if response.status_code != HTTPStatus.OK:
            Credential.objects.filter(pk=credential.pk).update(consumed_at=None)
            return response
        return self._bind_tokens(response, grant)

    def _bind_tokens(self, response: HttpResponse, grant: Grant) -> HttpResponse:
        """Attach only newly issued tokens whose immutable approval still matches."""
        payload = json.loads(response.content)
        for key, token_kind in (("access_token", Token.Type.ACCESS_TOKEN), ("refresh_token", Token.Type.REFRESH_TOKEN)):
            token = Token.objects.get(hash=get_adapter().hash_token(payload[key]), type=token_kind)
            if (
                token.get_resources() != [grant.resource]
                or READ_SCOPE not in token.get_scopes()
                or not set(token.get_scopes()).issubset(set(grant.scopes) & SCOPES)
                or token.user_id != grant.user_id
                or token.client_id != grant.client_id
                or token.expires_at is None
            ):
                grant.revoke()
                token.delete()
                return oauth_error("invalid_grant")
            token.data = {**(token.data or {}), "grant_id": str(grant.pk)}
            token.save(update_fields=["data"])
            Credential.objects.create(grant=grant, hash=token.hash, kind=token_kind, expires_at=token.expires_at)
        return response


class Revocation(ConfiguredProvider, RevokeView):
    """Revoke an entire approval, including previously issued access tokens."""

    @transaction.atomic
    def post(self, request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        """Client mismatch must never revoke another client's family."""
        client = Client.objects.filter(pk=request.POST.get("client_id", "")).first()
        if not is_mcp_client(client):
            return oauth_error("invalid_client", 401)
        credential = Credential.objects.filter(
            hash=get_adapter().hash_token(request.POST.get("token", "")),
            grant__client=client,
            kind__in=[Token.Type.ACCESS_TOKEN, Token.Type.REFRESH_TOKEN],
        ).first()
        if credential:
            grant = Grant.objects.select_for_update().get(pk=credential.grant_id)
            grant.revoke()
        # Allauth handles the RFC 7009 response; only pass known own-client tokens.
        if credential:
            return super().post(request, *args, **kwargs)
        return HttpResponse(status=200)


@login_required
@require_http_methods(["GET", "POST"])
def connected_apps(request: HttpRequest) -> HttpResponse:
    """List or revoke only this user's approvals; POST requires Django CSRF."""
    if not request.user.is_active or request.user.is_demo:
        raise PermissionDenied
    if request.method == "POST":
        form = DisconnectForm(request.POST)
        if not form.is_valid():
            return HttpResponse(status=HTTPStatus.BAD_REQUEST)
        with transaction.atomic():
            grant = get_object_or_404(
                Grant.objects.select_for_update(), pk=form.cleaned_data["grant_id"], user=request.user
            )
            grant.revoke()
        return redirect("mcp_auth:connected_apps")
    return render(
        request,
        "mcp_auth/connected_apps.html",
        {"grants": Grant.objects.filter(user=request.user, revoked_at__isnull=True).select_related("client")},
    )


def unavailable(_request: HttpRequest) -> HttpResponse:
    """Unsupported allauth endpoints are never reachable as protocol handlers."""
    return HttpResponse(status=HTTPStatus.NOT_FOUND)
