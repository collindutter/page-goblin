"""Additional boundary checks against endpoint-issued codes and tokens."""

from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from allauth.core.internal import jwkkit
from allauth.idp.oidc.adapter import get_adapter
from allauth.idp.oidc.models import Token
from asgiref.sync import sync_to_async
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.urls import reverse
from django.utils import timezone

from core.models import BookClubMembership, User
from mcp_auth.config import READ_SCOPE, get_oauth_config
from mcp_auth.models import Credential, Grant
from mcp_auth.tests.test_oauth_lifecycle import (
    ISSUER,
    REDIRECT,
    RESOURCE,
    approve,
    authorization_params,
    consent_request,
    exchange,
    mint,
    refresh,
)
from mcp_auth.tokens import OAuthTokenVerifier, load_access_token

pytestmark = pytest.mark.django_db


def test_authorization_login_uses_existing_allauth_account(flow):
    """No user is provisioned or selected from OAuth request parameters."""
    browser, _, _, app = flow
    browser.logout()
    response = browser.get(reverse("idp:oidc:authorization"), authorization_params(app))
    assert response.status_code == 302
    assert urlsplit(response["Location"]).path == reverse("account_login")


def test_absent_pkce_and_resource_fields(flow):
    """Omission is rejected, not only malformed present values."""
    browser, _, clubs, app = flow
    for field in ("resource", "code_challenge", "code_challenge_method"):
        params = authorization_params(app)
        params.pop(field)
        assert browser.get(reverse("idp:oidc:authorization"), params).status_code == 400
    code = approve(browser, app, clubs)
    assert (
        browser.post(
            reverse("idp:oidc:token"), {"client_id": app.pk, "grant_type": "authorization_code", "code": code}
        ).status_code
        == 400
    )
    payload = exchange(browser, app, code).json()
    assert (
        browser.post(
            reverse("idp:oidc:token"),
            {"client_id": app.pk, "grant_type": "refresh_token", "refresh_token": payload["refresh_token"]},
        ).status_code
        == 400
    )


def test_code_replay_revokes_family(flow):
    """Durable code replay evidence revokes the issued family per RFC 6749."""
    browser, _, clubs, app = flow
    code = approve(browser, app, clubs)
    issued = exchange(browser, app, code).json()
    credential = Credential.objects.get(hash=get_adapter().hash_token(code))
    assert credential.consumed_at is not None
    assert exchange(browser, app, code).json()["error"] == "invalid_grant"
    assert load_access_token(issued["access_token"]) is None
    assert refresh(browser, app, issued["refresh_token"]).status_code == 400


def test_multiple_resource_parameters_rejected(flow):
    """Audience checks do not collapse repeated parameters to the last value."""
    browser, _, clubs, app = flow
    params = authorization_params(app)
    params["resource"] = [RESOURCE, RESOURCE]
    assert browser.get(reverse("idp:oidc:authorization"), params).status_code == 400
    code = approve(browser, app, clubs)
    assert exchange(browser, app, code, resource=[RESOURCE, RESOURCE]).status_code == 400


def test_native_loopback_exception_only_changes_port(flow):
    """Native IPv4 loopback has variable ports, not variable paths or queries."""
    browser, _, clubs, app = flow
    app.redirect_uris = "http://127.0.0.1:8001/callback?native=1"
    app.save()
    uri = "http://127.0.0.1:49152/callback?native=1"
    code = approve(browser, app, clubs, redirect_uri=uri)
    assert exchange(browser, app, code, redirect_uri=uri).status_code == 200
    for wrong in ["http://localhost:49152/callback?native=1", uri + "&extra=1", uri.replace("callback", "elsewhere")]:
        params = authorization_params(app, redirect_uri=wrong)
        assert browser.get(reverse("idp:oidc:authorization"), params).status_code == 400


def test_removed_membership_invalidates_pending_consent_choice(flow):
    """Re-evaluate POST choices instead of trusting the list displayed at GET."""
    browser, user, clubs, app = flow
    signed, _ = consent_request(browser, app)
    BookClubMembership.objects.filter(user=user, book_club=clubs[0]).delete()
    response = browser.post(
        reverse("idp:oidc:authorization"),
        {"request": signed, "action": "grant", "clubs": [str(clubs[0].pk)], "scopes": [READ_SCOPE]},
    )
    assert response.status_code == 200
    assert response.context["form"].errors
    assert not Grant.objects.exists()


def test_consent_post_cannot_override_signed_protocol_parameters(flow):
    """Client, callback, PKCE, and resource stay bound to the exact signed request."""
    browser, _, clubs, app = flow
    signed, _ = consent_request(browser, app)
    response = browser.post(
        reverse("idp:oidc:authorization"),
        {
            "request": signed,
            "action": "grant",
            "clubs": [str(clubs[0].pk)],
            "scopes": [READ_SCOPE],
            "client_id": "evil",
            "redirect_uri": "https://evil.example/callback",
            "resource": "https://evil.example/mcp",
            "code_challenge_method": "plain",
            "code_challenge": "evil",
        },
    )
    assert response.status_code == 302
    assert response["Location"].startswith(REDIRECT + "?")
    code = parse_qs(urlsplit(response["Location"]).query)["code"][0]
    payload = exchange(browser, app, code).json()
    assert load_access_token(payload["access_token"]) is not None


def test_unapproved_allauth_token_is_rejected(flow):
    """An allauth access token without its approval ledger must never authorize MCP."""
    payload, _ = mint(flow)
    Credential.objects.filter(hash=get_adapter().hash_token(payload["access_token"])).delete()
    assert load_access_token(payload["access_token"]) is None


@pytest.mark.parametrize("kind", [Token.Type.ACCESS_TOKEN, Token.Type.REFRESH_TOKEN, Token.Type.AUTHORIZATION_CODE])
def test_expired_credentials(flow, kind):
    """Token and ledger expiry are enforced independently of family revocation."""
    browser, _, clubs, app = flow
    code = approve(browser, app, clubs)
    if kind == Token.Type.AUTHORIZATION_CODE:
        Credential.objects.filter(kind=kind).update(expires_at=timezone.now() - timedelta(seconds=1))
        assert exchange(browser, app, code).status_code == 400
    else:
        payload = exchange(browser, app, code).json()
        key = "access_token" if kind == Token.Type.ACCESS_TOKEN else "refresh_token"
        Token.objects.by_value(payload[key]).update(expires_at=timezone.now() - timedelta(seconds=1))
        if kind == Token.Type.ACCESS_TOKEN:
            assert load_access_token(payload[key]) is None
        else:
            assert refresh(browser, app, payload[key]).status_code == 400


def test_two_users_same_client_have_separate_approvals(flow):
    """Same OAuth client cannot merge users or share one mutable club grant."""
    browser, first_user, clubs, app = flow
    first_code = approve(browser, app, [clubs[0]])
    second_user = User.objects.create_user(username="second-reader")
    BookClubMembership.objects.create(user=second_user, book_club=clubs[1])
    browser.force_login(second_user)
    second_code = approve(browser, app, [clubs[1]])
    first = load_access_token(exchange(browser, app, first_code).json()["access_token"])
    second = load_access_token(exchange(browser, app, second_code).json()["access_token"])
    assert first is not None and first.claims is not None
    assert second is not None and second.claims is not None
    assert first.subject == str(first_user.pk)
    assert second.subject == str(second_user.pk)
    assert first.claims["club_ids"] == [str(clubs[0].pk)]
    assert second.claims["club_ids"] == [str(clubs[1].pk)]


@pytest.mark.parametrize(
    "issuer,resource",
    [
        (ISSUER + "/", RESOURCE),
        (ISSUER + "?", RESOURCE),
        ("https://user@pagegoblin.example", RESOURCE),
        ("https://bad host.example", "https://bad host.example/mcp"),
        (ISSUER, RESOURCE + "/"),
        ("http://pagegoblin.example", "http://pagegoblin.example/mcp"),
    ],
)
def test_invalid_config_is_fail_closed(settings, issuer, resource):
    """Malformed issuer and noncanonical MCP paths do not produce discovery."""
    settings.MCP_OAUTH_ISSUER = issuer
    settings.MCP_RESOURCE_URL = resource
    assert get_oauth_config() is None


def test_private_key_validation_is_bounded_cached(settings):
    """Repeated requests don't parse the secret key; changes are revalidated."""
    with patch("mcp_auth.config.jwkkit.load_pem", wraps=jwkkit.load_pem) as parse:
        assert get_oauth_config() is not None
        assert get_oauth_config() is not None
        assert parse.call_count == 1
        settings.IDP_OIDC_PRIVATE_KEY = "invalid secret"
        assert get_oauth_config() is None
        assert parse.call_count == 2


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_async_sdk_verifier_contract(flow):
    """The public MCP TokenVerifier awaits the database-backed approval check."""
    payload, grant = await sync_to_async(mint)(flow)
    verifier = OAuthTokenVerifier()
    token = await verifier.verify_token(payload["access_token"])
    assert token is not None and token.claims is not None
    assert token.claims["grant_id"] == str(grant.pk)
    await sync_to_async(grant.revoke)()
    assert await verifier.verify_token(payload["access_token"]) is None


def test_sensitive_oauth_responses_are_not_cacheable(flow):
    """Consent, protocol errors and token responses must not be cached."""
    browser, _, clubs, app = flow
    _, page = consent_request(browser, app)
    assert page["Cache-Control"] == "no-store"
    assert page["Pragma"] == "no-cache"
    code = approve(browser, app, clubs)
    issued = exchange(browser, app, code)
    assert issued["Cache-Control"] == "no-store"
    assert issued["Pragma"] == "no-cache"
    error = exchange(browser, app, code)
    assert error["Cache-Control"] == "no-store"
    assert error["Pragma"] == "no-cache"


@pytest.mark.parametrize(
    "setting,value",
    [
        ("skip_consent", True),
        ("allow_uri_wildcards", True),
        ("grant_types", "authorization_code\nrefresh_token\nclient_credentials"),
    ],
)
def test_unsafe_registration_is_rejected_at_every_boundary(flow, setting, value):
    """Admin reconfiguration cannot bypass mandatory consent or grant limits."""
    browser, _, _, app = flow
    payload, _ = mint(flow)
    setattr(app, setting, value)
    app.save()
    assert browser.get(reverse("idp:oidc:authorization"), authorization_params(app)).status_code == 400
    assert refresh(browser, app, payload["refresh_token"]).status_code == 401
    assert load_access_token(payload["access_token"]) is None


def test_only_https_and_ip_loopback_redirects_supported(flow):
    """Unsafe or arbitrary schemes are not accepted, even if registered."""
    browser, _, _, app = flow
    app.redirect_uris = "javascript:alert(1)"
    app.save()
    assert (
        browser.get(
            reverse("idp:oidc:authorization"), authorization_params(app, redirect_uri=app.redirect_uris)
        ).status_code
        == 400
    )


def test_invalid_disconnect_identifier_is_not_server_error(flow):
    """Malformed and missing IDs never reach a UUID ORM lookup."""
    browser, _, _, _ = flow
    for post in ({}, {"grant_id": "not-a-uuid"}):
        assert browser.post(reverse("mcp_auth:connected_apps"), post).status_code == 400


def test_refresh_cannot_replace_approved_clubs(flow):
    """Refresh ignores injected club choices instead of mutating the approval."""
    browser, _, clubs, app = flow
    payload, grant = mint(flow)
    rotated = refresh(browser, app, payload["refresh_token"], clubs=str(clubs[1].pk), grant_id="other-grant")
    assert rotated.status_code == 200
    token = load_access_token(rotated.json()["access_token"])
    assert token is not None and token.claims is not None
    assert token.claims["club_ids"] == [str(clubs[0].pk)]
    grant.refresh_from_db()
    assert grant.club_ids == [str(clubs[0].pk)]


def test_consent_denial_preserves_client_state_without_approval(flow):
    """Cancel returns a denial to the validated callback, never issuing a code."""
    browser, _, _, app = flow
    signed, _ = consent_request(browser, app)
    response = browser.post(reverse("idp:oidc:authorization"), {"request": signed, "action": "deny"})
    assert response.status_code == 302
    params = parse_qs(urlsplit(response["Location"]).query)
    assert params == {"error": ["access_denied"], "state": ["state-123"]}
    assert not Grant.objects.exists()


def test_public_and_encrypted_keys_fail_closed(settings):
    """Public-only and encrypted keys cannot serve as signing secrets."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    values = [
        key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b"test-only"),
        ),
    ]
    for value in values:
        settings.IDP_OIDC_PRIVATE_KEY = value.decode()
        assert get_oauth_config() is None


def test_unsupported_signing_algorithm_fails_closed(settings):
    """Backend algorithm failures disable OAuth instead of raising during boot."""
    settings.MCP_OAUTH_ISSUER = "https://unsupported.example"
    settings.MCP_RESOURCE_URL = "https://unsupported.example/mcp"
    with patch("mcp_auth.config.jwkkit.load_pem", side_effect=UnsupportedAlgorithm):
        assert get_oauth_config() is None


@pytest.mark.parametrize("key_size,accepted", [(1024, False), (2048, True)])
def test_rsa_signing_key_strength(settings, key_size, accepted):
    """Only RSA private signing keys meeting the strength minimum enable OAuth."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    settings.IDP_OIDC_PRIVATE_KEY = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    assert (get_oauth_config() is not None) == accepted
