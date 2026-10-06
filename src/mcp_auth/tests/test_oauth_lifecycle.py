"""Exercise allauth protocol handlers, not a second implementation of OAuth."""

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import pytest
from allauth.idp.oidc.adapter import get_adapter
from allauth.idp.oidc.models import Client, Token
from django.core.signing import Signer
from django.test import Client as Browser
from django.urls import reverse
from django.utils import timezone

from core.models import BookClub, User
from mcp_auth.config import READ_SCOPE, WRITE_SCOPE, get_oauth_config
from mcp_auth.models import Credential, Grant
from mcp_auth.tokens import load_access_token

pytestmark = pytest.mark.django_db
VERIFIER = "a" * 64
REDIRECT = "https://client.example/callback"
ISSUER = "https://pagegoblin.example"
RESOURCE = f"{ISSUER}/mcp"


def authorization_params(app, **overrides: object):
    """Use S256 PKCE and an explicit canonical resource."""
    challenge = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
    return {
        "client_id": app.pk,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": READ_SCOPE,
        "resource": RESOURCE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "state-123",
        **overrides,
    }


def consent_request(browser, app, **overrides: object):
    """Obtain the signed authorization request from the actual consent view."""
    response = browser.get(reverse("idp:oidc:authorization"), authorization_params(app, **overrides))
    assert response.status_code == 200
    assert "form" in response.context
    return response.context["form"]["request"].value(), response


def approve(browser, app, clubs, scopes=None, **overrides: object):
    """Approve a concrete flow and return the emitted allauth code."""
    signed, _ = consent_request(browser, app, **overrides)
    response = browser.post(
        reverse("idp:oidc:authorization"),
        {
            "request": signed,
            "action": "grant",
            "clubs": [str(club.pk) for club in clubs],
            "scopes": scopes or [READ_SCOPE],
        },
    )
    assert response.status_code == 302, response.content
    params = parse_qs(urlsplit(response["Location"]).query)
    assert params.get("state") == ["state-123"]
    assert "error" not in params, params
    return params["code"][0]


def exchange(browser, app, code, **overrides: object):
    """Exchange a real authorization code at the allauth token endpoint."""
    return browser.post(
        reverse("idp:oidc:token"),
        {
            "grant_type": "authorization_code",
            "client_id": app.pk,
            "code": code,
            "code_verifier": VERIFIER,
            "redirect_uri": REDIRECT,
            "resource": RESOURCE,
            **overrides,
        },
    )


def mint(flow, scopes=None):
    """Return actual endpoint tokens and their immutable approval for integration users."""
    browser, _, clubs, app = flow
    code = approve(browser, app, [clubs[0]], scopes, scope=" ".join(scopes or [READ_SCOPE]))
    response = exchange(browser, app, code)
    assert response.status_code == 200, response.content
    return response.json(), Grant.objects.latest("created_at")


def refresh(browser, app, value, **overrides: object):
    """Use the real refresh grant handler, with no fixture token shortcuts."""
    return browser.post(
        reverse("idp:oidc:token"),
        {
            "grant_type": "refresh_token",
            "client_id": app.pk,
            "refresh_token": value,
            "resource": RESOURCE,
            **overrides,
        },
    )


def test_authorize_refresh_revoke_lifecycle(flow):
    """Approved clubs and scopes persist, and revoke invalidates every token."""
    browser, user, clubs, app = flow
    payload, grant = mint(flow)
    token = load_access_token(payload["access_token"])
    assert token is not None
    assert token.subject == str(user.pk)
    assert token.client_id == app.pk
    assert token.scopes == [READ_SCOPE]
    assert token.resource == RESOURCE
    assert token.claims == {"club_ids": [str(clubs[0].pk)], "grant_id": str(grant.pk), "iss": ISSUER}
    assert token.expires_at is not None
    assert token.expires_at > timezone.now().timestamp()
    stored = Token.objects.get(hash=get_adapter().hash_token(payload["access_token"]))
    assert stored.hash != payload["access_token"]
    assert payload["refresh_token"] not in str(stored.data)
    rotated = refresh(browser, app, payload["refresh_token"])
    assert rotated.status_code == 200, rotated.content
    new = rotated.json()
    assert new["refresh_token"] != payload["refresh_token"]
    new_token = load_access_token(new["access_token"])
    assert new_token is not None
    assert new_token.claims == token.claims
    assert load_access_token(payload["access_token"]) is not None
    assert (
        browser.post(reverse("idp:oidc:revoke"), {"client_id": app.pk, "token": new["refresh_token"]}).status_code
        == 200
    )
    assert load_access_token(payload["access_token"]) is None
    assert load_access_token(new["access_token"]) is None
    assert refresh(browser, app, new["refresh_token"]).status_code == 400
    assert refresh(browser, app, payload["refresh_token"]).status_code == 400


def test_revoked_grant_blocks_retained_tokens(flow):
    """Revocation status is authoritative even when credential rows remain."""
    browser, _, _, app = flow
    payload, grant = mint(flow)
    assert load_access_token(payload["access_token"]) is not None
    Grant.objects.filter(pk=grant.pk).update(revoked_at=timezone.now())
    assert Token.objects.filter(hash=get_adapter().hash_token(payload["access_token"])).exists()
    assert Credential.objects.filter(grant=grant, kind=Token.Type.ACCESS_TOKEN).exists()
    assert load_access_token(payload["access_token"]) is None
    assert refresh(browser, app, payload["refresh_token"]).status_code == 400


def test_refresh_replay_revokes_family(flow):
    """A consumed refresh hash remains evidence after allauth deletes its row."""
    browser, _, _, app = flow
    payload, grant = mint(flow)
    rotated = refresh(browser, app, payload["refresh_token"]).json()
    old = Credential.objects.get(hash=get_adapter().hash_token(payload["refresh_token"]))
    assert old.consumed_at is not None
    replay = refresh(browser, app, payload["refresh_token"])
    assert replay.json()["error"] == "invalid_grant"
    grant.refresh_from_db()
    assert grant.revoked_at is not None
    assert load_access_token(payload["access_token"]) is None
    assert load_access_token(rotated["access_token"]) is None
    assert refresh(browser, app, rotated["refresh_token"]).status_code == 400


@pytest.mark.parametrize(
    "changes", [{"code_challenge": ""}, {"code_challenge_method": "plain"}, {"code_challenge_method": ""}]
)
def test_authorization_requires_s256(flow, changes):
    """All client authorizations must use S256."""
    browser, _, _, app = flow
    response = browser.get(reverse("idp:oidc:authorization"), authorization_params(app, **changes))
    assert response.status_code == 400
    assert not Grant.objects.exists()


@pytest.mark.parametrize("verifier", ["", "b" * 64])
def test_wrong_pkce_does_not_consume_code(flow, verifier):
    """Allauth rejects wrong/missing verifier; valid redemption remains possible."""
    browser, _, clubs, app = flow
    code = approve(browser, app, clubs)
    response = exchange(browser, app, code, code_verifier=verifier)
    assert response.status_code == 400
    assert not Token.objects.filter(type=Token.Type.ACCESS_TOKEN).exists()
    assert exchange(browser, app, code).status_code == 200
    assert exchange(browser, app, code).status_code == 400


@pytest.mark.parametrize(
    "uri",
    [
        f"{REDIRECT}?extra=1",
        f"{REDIRECT}#fragment",
        "https://evil.example/callback",
        "https://user@client.example/callback",
    ],
)
def test_exact_redirect_required(flow, uri):
    """Do not inherit allauth's permissive query-subset redirect matcher."""
    browser, _, _, app = flow
    response = browser.get(reverse("idp:oidc:authorization"), authorization_params(app, redirect_uri=uri))
    assert response.status_code == 400


def test_code_redirect_mismatch(flow):
    """The exchange must use the exact callback from the signed request."""
    browser, _, clubs, app = flow
    code = approve(browser, app, clubs)
    assert exchange(browser, app, code, redirect_uri=f"{REDIRECT}?x=1").status_code == 400
    assert exchange(browser, app, code).status_code == 200


@pytest.mark.parametrize("resource", ["", "https://evil.example/mcp", f"{RESOURCE}/child"])
def test_wrong_or_absent_audience_rejected_at_all_endpoints(flow, resource):
    """No absent-audience or prefix-audience fallback is accepted."""
    browser, _, clubs, app = flow
    response = browser.get(reverse("idp:oidc:authorization"), authorization_params(app, resource=resource))
    assert response.status_code == 400
    code = approve(browser, app, clubs)
    assert exchange(browser, app, code, resource=resource).json()["error"] == "invalid_target"
    payload = exchange(browser, app, code).json()
    assert refresh(browser, app, payload["refresh_token"], resource=resource).json()["error"] == "invalid_target"
    token = Token.objects.get(hash=get_adapter().hash_token(payload["access_token"]))
    token.set_resources([resource] if resource else [])
    token.save()
    assert load_access_token(payload["access_token"]) is None


def test_default_read_write_explicit_and_no_escalation(flow):
    """Write is unselected by default and never gained during refresh."""
    browser, _, clubs, app = flow
    _, page = consent_request(browser, app, scope=f"{READ_SCOPE} {WRITE_SCOPE}")
    assert page.context["form"]["scopes"].value() == [READ_SCOPE]
    payload, _ = mint(flow)
    assert (
        refresh(browser, app, payload["refresh_token"], scope=f"{READ_SCOPE} {WRITE_SCOPE}").json()["error"]
        == "invalid_scope"
    )
    assert refresh(browser, app, payload["refresh_token"], scope=WRITE_SCOPE).json()["error"] == "invalid_scope"
    signed, _ = consent_request(browser, app)
    bad = browser.post(
        reverse("idp:oidc:authorization"),
        {
            "request": signed,
            "action": "grant",
            "clubs": [str(clubs[0].pk)],
            "scopes": [READ_SCOPE, WRITE_SCOPE],
        },
    )
    assert bad.status_code == 200
    assert bad.context["form"].errors
    write_tokens, _ = mint(flow, [READ_SCOPE, WRITE_SCOPE])
    narrowed = refresh(browser, app, write_tokens["refresh_token"], scope=READ_SCOPE)
    assert narrowed.status_code == 200
    narrowed_token = load_access_token(narrowed.json()["access_token"])
    assert narrowed_token is not None
    assert narrowed_token.scopes == [READ_SCOPE]
    assert (
        refresh(browser, app, narrowed.json()["refresh_token"], scope=f"{READ_SCOPE} {WRITE_SCOPE}").status_code == 400
    )


def test_club_and_user_injection_rejected(flow):
    """Signed consent cannot move across identities or include nonmember clubs."""
    browser, _, clubs, app = flow
    outsider = User.objects.create_user(username="outsider")
    other_club = BookClub.objects.create(name="Private", shortcode="PRIVAT")
    signed, _ = consent_request(browser, app)
    post = {"request": signed, "action": "grant", "clubs": [str(other_club.pk)], "scopes": [READ_SCOPE]}
    response = browser.post(reverse("idp:oidc:authorization"), post)
    assert response.status_code == 200
    assert response.context["form"].errors
    assert not Grant.objects.exists()
    browser.force_login(outsider)
    post["clubs"] = [str(clubs[0].pk)]
    assert browser.post(reverse("idp:oidc:authorization"), post).status_code == 403
    assert not Grant.objects.exists()


def test_outstanding_flows_are_independent(flow):
    """Approving a later flow cannot change a previous code's clubs."""
    browser, _, clubs, app = flow
    first = approve(browser, app, [clubs[0]])
    second = approve(browser, app, [clubs[1]])
    one = exchange(browser, app, first).json()
    two = exchange(browser, app, second).json()
    one_token = load_access_token(one["access_token"])
    two_token = load_access_token(two["access_token"])
    assert one_token is not None and one_token.claims is not None
    assert two_token is not None and two_token.claims is not None
    assert one_token.claims["club_ids"] == [str(clubs[0].pk)]
    assert two_token.claims["club_ids"] == [str(clubs[1].pk)]


@pytest.mark.parametrize("field", ["is_active", "is_demo"])
def test_inactive_and_demo_users_fail_closed(flow, field):
    """Identity state is checked at verification and refresh, not just consent."""
    browser, user, _, app = flow
    payload, _ = mint(flow)
    setattr(user, field, field == "is_demo")
    user.save()
    assert load_access_token(payload["access_token"]) is None
    assert refresh(browser, app, payload["refresh_token"]).status_code == 400
    if field == "is_demo":
        assert browser.get(reverse("idp:oidc:authorization"), authorization_params(app)).status_code == 403


def test_connected_apps_revoke_and_cross_user_csrf(flow):
    """Only an owning user with valid CSRF may revoke a displayed grant."""
    browser, user, _, _ = flow
    payload, grant = mint(flow)
    assert browser.get(reverse("mcp_auth:connected_apps")).context["grants"].get().pk == grant.pk
    secure = Browser(enforce_csrf_checks=True)
    secure.force_login(user)
    page = secure.get(reverse("mcp_auth:connected_apps"))
    assert page.status_code == 200
    post = {"grant_id": str(grant.pk)}
    assert secure.post(reverse("mcp_auth:connected_apps"), post).status_code == 403
    other = User.objects.create_user(username="other")
    browser.force_login(other)
    assert not browser.get(reverse("mcp_auth:connected_apps")).context["grants"].exists()
    assert browser.post(reverse("mcp_auth:connected_apps"), post).status_code == 404
    assert load_access_token(payload["access_token"]) is not None
    post["csrfmiddlewaretoken"] = secure.cookies["csrftoken"].value
    assert secure.post(reverse("mcp_auth:connected_apps"), post).status_code == 302
    assert load_access_token(payload["access_token"]) is None


def test_consent_csrf_enforced(flow):
    """Initial OAuth GET is public but actual approval POST requires CSRF."""
    _, user, clubs, app = flow
    browser = Browser(enforce_csrf_checks=True)
    browser.force_login(user)
    signed, _ = consent_request(browser, app)
    post = {"request": signed, "action": "grant", "clubs": [str(clubs[0].pk)], "scopes": [READ_SCOPE]}
    assert browser.post(reverse("idp:oidc:authorization"), post).status_code == 403
    post["csrfmiddlewaretoken"] = browser.cookies["csrftoken"].value
    response = browser.post(reverse("idp:oidc:authorization"), post)
    assert response.status_code == 302
    code = parse_qs(urlsplit(response["Location"]).query)["code"][0]
    assert exchange(browser, app, code).status_code == 200


def test_wrong_client_cannot_revoke_or_replay_other_family(flow):
    """Foreign client_id must not trigger family replay revocation."""
    browser, _, _, app = flow
    payload, grant = mint(flow)
    rotated = refresh(browser, app, payload["refresh_token"]).json()
    other = Client.objects.get(pk=app.pk)
    other.pk = "another-public-client"
    other.save()
    assert refresh(browser, other, payload["refresh_token"]).status_code == 400
    assert (
        browser.post(reverse("idp:oidc:revoke"), {"client_id": other.pk, "token": rotated["access_token"]}).status_code
        == 200
    )
    grant.refresh_from_db()
    assert grant.revoked_at is None
    assert load_access_token(rotated["access_token"]) is not None


def test_canonical_discovery_and_missing_config(flow, settings):
    """Host injection does not influence metadata; missing secrets affect no website pages."""
    browser, _, _, _ = flow
    response = browser.get(reverse("idp:oidc:configuration"), HTTP_HOST="other-host.example")
    assert response.status_code == 200
    metadata = response.json()
    assert metadata["issuer"] == ISSUER
    for name in ["authorization_endpoint", "token_endpoint", "revocation_endpoint", "jwks_uri"]:
        assert metadata[name].startswith(ISSUER + "/")
    assert metadata["grant_types_supported"] == ["authorization_code", "refresh_token"]
    assert "registration_endpoint" not in metadata
    assert "device_authorization_endpoint" not in metadata
    assert browser.get(reverse("idp:oidc:jwks")).json()["keys"][0]["kty"] == "RSA"
    settings.IDP_OIDC_PRIVATE_KEY = ""
    assert get_oauth_config() is None
    assert browser.get(reverse("idp:oidc:configuration")).status_code == 503
    assert browser.get(reverse("mcp_auth:connected_apps")).status_code == 200


@pytest.mark.parametrize(
    "grant_type", ["implicit", "password", "client_credentials", "urn:ietf:params:oauth:grant-type:device_code"]
)
def test_unsupported_grants(flow, grant_type):
    """Even misconfigured clients cannot enable other grant types."""
    browser, _, _, app = flow
    assert (
        browser.post(reverse("idp:oidc:token"), {"grant_type": grant_type, "client_id": app.pk}).json()["error"]
        == "unsupported_grant_type"
    )


def test_expired_consent_and_tampering(flow):
    """Consent is time-limited and signed, not a mutable session grant."""
    browser, _, clubs, app = flow
    signed, _ = consent_request(browser, app)
    scopes, info = Signer().unsign_object(signed)
    info["consent_expires"] = 0
    expired = Signer().sign_object((scopes, info))
    post = {"request": expired, "action": "grant", "clubs": [str(clubs[0].pk)], "scopes": [READ_SCOPE]}
    assert browser.post(reverse("idp:oidc:authorization"), post).status_code == 403
    post["request"] = signed + "tampered"
    assert browser.post(reverse("idp:oidc:authorization"), post).status_code == 403
