"""Exercise browser consent and a public MCP client against the deployed ASGI stack."""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

import httpx2
import pytest
from allauth.idp.oidc.adapter import get_adapter
from allauth.idp.oidc.models import Client as OAuthClient
from allauth.idp.oidc.models import Token
from django.core.cache import cache
from django.urls import reverse
from mcp import Client
from mcp.client.auth import PKCEParameters
from mcp.client.streamable_http import streamable_http_client

from core.models import BookClub, ManagementAction, MCPSpentRefreshToken, Meeting
from page_goblin.asgi import create_application

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mcp.client._transport import TransportStreams

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.anyio]
ORIGIN = "https://testserver"
RESOURCE = f"{ORIGIN}/mcp"
CALLBACK = "http://127.0.0.1:49152/callback"
SCOPES = ["club:read", "club:write"]
DISCOVER = {"jsonrpc": "2.0", "id": 1, "method": "discover", "params": {}}


class HiddenFields(HTMLParser):
    """Read CSRF, login continuation, and signed request fields from rendered forms."""

    def __init__(self, html: str) -> None:
        """Collect the hidden inputs from a rendered page."""
        super().__init__()
        self.values: dict[str, str] = {}
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Preserve decoded values as a browser would when submitting the form."""
        fields = dict(attrs)
        if tag == "input" and fields.get("type") == "hidden" and (name := fields.get("name")):
            self.values[name] = fields.get("value") or ""


@dataclass
class RegisteredClient:
    """Public information a client obtained through discovery and registration."""

    client_id: str
    authorize_url: str
    token_url: str
    revoke_url: str


@pytest.fixture
def anyio_backend():
    """Keep the SDK lifespan and requests in the same asyncio task."""
    return "asyncio"


@pytest.fixture
def configured(settings):
    """Expose a canonical HTTPS origin and isolate DCR/login rate counters."""
    settings.MCP_PUBLIC_URL = ORIGIN
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.INTERNAL_IPS = []
    settings.MCP_WRITES_ENABLED = True
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
async def application(configured):
    """Run the deployed MCP and Django application without starting a server."""
    app = create_application()
    async with app.router.lifespan_context(app):
        yield httpx2.ASGITransport(app=app)


@pytest.fixture
async def http(application):
    """Use a non-browser transport without the user's Django session cookies."""
    async with httpx2.AsyncClient(transport=application, base_url=ORIGIN) as client:
        yield client


@pytest.fixture
async def registered(http):
    """Follow the actual challenge/metadata chain, then register without a pre-shared secret."""
    response = await http.post(RESOURCE, json=DISCOVER)
    assert response.status_code == 401
    metadata_url = f"{ORIGIN}/.well-known/oauth-protected-resource/mcp"
    assert f'resource_metadata="{metadata_url}"' in response.headers["www-authenticate"]
    resource = (await http.get(metadata_url)).raise_for_status().json()
    assert resource["resource"] == RESOURCE
    assert set(SCOPES) <= set(resource["scopes_supported"])
    [issuer] = resource["authorization_servers"]
    assert issuer.rstrip("/") == ORIGIN
    server = (await http.get(f"{issuer.rstrip('/')}/.well-known/oauth-authorization-server")).json()
    assert server["issuer"] == issuer
    assert "S256" in server["code_challenge_methods_supported"]
    response = await http.post(
        server["registration_endpoint"],
        json={
            "client_name": "PageGoblin CLI test",
            "redirect_uris": [CALLBACK],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert response.status_code == 201, response.text
    registration = response.json()
    assert not registration.get("client_secret")
    return RegisteredClient(
        registration["client_id"],
        server["authorization_endpoint"],
        server["token_endpoint"],
        server["revocation_endpoint"],
    )


async def consent_page(browser, registered, user):
    """Enter through the client redirect and sign in through the actual allauth login page."""
    pkce = PKCEParameters.generate()
    consent = await browser.get(
        registered.authorize_url,
        params={
            "client_id": registered.client_id,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "resource": RESOURCE,
            "redirect_uri": CALLBACK,
            "state": "test-client-state",
            "code_challenge": pkce.code_challenge,
            "code_challenge_method": "S256",
        },
        follow_redirects=True,
    )
    assert consent.url.path == reverse("account_login")
    login_fields = HiddenFields(consent.text).values
    consent = await browser.post(
        consent.url.path,
        data={**login_fields, "login": user.username, "password": "testpass123"},
        headers={"Origin": ORIGIN},
        follow_redirects=True,
    )
    assert str(consent.url).split("?")[0] == registered.authorize_url
    assert all(scope in consent.text for scope in SCOPES)
    # Chromium needs a non-null Origin for the consent POST, but must not send a referrer to the client.
    assert '<meta name="referrer" content="same-origin"' in consent.text
    return consent.text, pkce.code_verifier


async def submit_consent(browser, registered, form_html, action, club, granted_scopes):
    """Submit the signed request and CSRF value to the real allauth consent endpoint."""
    return await browser.post(
        registered.authorize_url,
        data={
            **HiddenFields(form_html).values,
            "action": action,
            "club_id": str(club.pk),
            "scopes": granted_scopes,
        },
        headers={"Origin": ORIGIN},
    )


def callback_query(response):
    """Stop at the registered loopback callback as the MCP client would."""
    assert response.status_code == 302
    redirect, query = response.headers["location"].split("?", 1)
    assert redirect == CALLBACK
    params = parse_qs(query)
    assert params["state"] == ["test-client-state"]
    return params


async def authorization_grant(application, http, registered, user, club, granted_scopes):
    """Exchange the code using a separate client with no logged-in browser session."""
    async with httpx2.AsyncClient(transport=application, base_url=ORIGIN) as browser:
        form_html, verifier = await consent_page(browser, registered, user)
        assert str(club.pk) in form_html
        redirect = await submit_consent(browser, registered, form_html, "grant", club, granted_scopes)
        [code] = callback_query(redirect)["code"]
    response = await http.post(
        registered.token_url,
        data={
            "grant_type": "authorization_code",
            "client_id": registered.client_id,
            "redirect_uri": CALLBACK,
            "resource": RESOURCE,
            "code": code,
            "code_verifier": verifier,
        },
    )
    tokens = response.raise_for_status().json()
    assert set(tokens["scope"].split()) == set(granted_scopes)
    return tokens


@asynccontextmanager
async def mcp_client(application, token):
    """Open an independent official Streamable HTTP client authenticated only by this grant."""
    async with httpx2.AsyncClient(transport=application, headers={"Authorization": f"Bearer {token}"}) as http:

        @asynccontextmanager
        async def transport() -> AsyncIterator[TransportStreams]:
            async with streamable_http_client(RESOURCE, http_client=http) as streams:
                yield streams[0], streams[1]

        async with Client(transport(), cache=None) as client:
            yield client


@pytest.fixture
def second_club(user):
    """The same user can authorize the same client for another club without changing the first grant."""
    return BookClub.objects.create_with_admin(name="Another membership", admin_user=user)


async def test_cancel_returns_only_an_access_denied_callback(application, registered, user, book_club):
    """Cancel returns control to the client without creating a code, access, or refresh token."""
    async with httpx2.AsyncClient(transport=application, base_url=ORIGIN) as browser:
        form_html, _ = await consent_page(browser, registered, user)
        response = await submit_consent(browser, registered, form_html, "cancel", book_club, SCOPES)
    params = callback_query(response)
    assert params["error"] == ["access_denied"]
    assert "code" not in params
    assert not await Token.objects.filter(client_id=registered.client_id).aexists()


async def test_consent_only_accepts_the_members_own_clubs(
    application, registered, other_user, other_membership, book_club, second_club
):
    """The picker must omit an unrelated club and the submitted choice must be validated too."""
    async with httpx2.AsyncClient(transport=application, base_url=ORIGIN) as browser:
        form_html, _ = await consent_page(browser, registered, other_user)
        assert str(book_club.pk) in form_html
        assert str(second_club.pk) not in form_html
        response = await submit_consent(browser, registered, form_html, "grant", second_club, SCOPES)
    assert response.status_code == 200
    assert "Select a valid choice" in response.text
    assert not await Token.objects.filter(client_id=registered.client_id).aexists()


async def test_scopes_club_and_user_are_per_grant(application, http, registered, user, book_club, second_club, meeting):
    """A second consent cannot broaden or retarget the first grant, even for a club admin."""
    write = await authorization_grant(application, http, registered, user, book_club, SCOPES)
    read = await authorization_grant(application, http, registered, user, second_club, ["club:read"])
    async with mcp_client(application, read["access_token"]) as client:
        context = await client.call_tool("get_club_context")
        assert not context.is_error, context.content
        assert context.structured_content["club_id"] == str(second_club.pk)
    async with mcp_client(application, write["access_token"]) as client:
        context = await client.call_tool("get_club_context")
        assert not context.is_error, context.content
        assert context.structured_content["club_id"] == str(book_club.pk)
        result = await client.call_tool(
            "manage_meeting",
            {"command": {"operation": "delete_meeting", "meeting_id": str(meeting.pk)}, "request_key": "oauth-delete"},
        )
        assert not result.is_error, result.content
    receipt = await ManagementAction.objects.aget()
    assert receipt.user_id == user.pk
    assert receipt.book_club_id == book_club.pk
    assert not await Meeting.objects.filter(pk=meeting.pk).aexists()


async def test_other_members_grant_loses_access_on_removal(
    application, http, registered, other_membership, other_user, book_club
):
    """An ordinary member gets their own permissions; removal invalidates access and refresh."""
    tokens = await authorization_grant(application, http, registered, other_user, book_club, SCOPES)
    async with mcp_client(application, tokens["access_token"]) as client:
        context = await client.call_tool("get_club_context")
        assert not context.is_error, context.content
        assert context.structured_content["club_id"] == str(book_club.pk)
        assert context.structured_content["can_manage"] is False
    await other_membership.adelete()
    response = await http.post(RESOURCE, json=DISCOVER, headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert response.status_code == 401
    response = await http.post(
        registered.token_url,
        data={
            "grant_type": "refresh_token",
            "client_id": registered.client_id,
            "refresh_token": tokens["refresh_token"],
        },
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


async def test_read_scope_survives_refresh_and_revocation(application, http, registered, user, book_club, meeting):
    """Refresh preserves a consent downscope; RFC 7009 revocation closes both grant credentials."""
    tokens = await authorization_grant(application, http, registered, user, book_club, ["club:read"])
    refresh_request = {"grant_type": "refresh_token", "client_id": registered.client_id, "resource": RESOURCE}
    response = await http.post(registered.token_url, data={**refresh_request, "refresh_token": tokens["refresh_token"]})
    renewed = response.raise_for_status().json()
    assert renewed["access_token"] != tokens["access_token"]
    async with mcp_client(application, renewed["access_token"]) as client:
        context = await client.call_tool("get_club_context")
        assert not context.is_error, context.content
        assert context.structured_content["club_id"] == str(book_club.pk)
    denied = await http.post(
        RESOURCE,
        headers={"Authorization": f"Bearer {renewed['access_token']}", "Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "manage_meeting",
                "arguments": {
                    "command": {"operation": "delete_meeting", "meeting_id": str(meeting.pk)},
                    "request_key": "oauth-denied",
                },
            },
        },
    )
    assert denied.status_code == 403
    assert 'error="insufficient_scope"' in denied.headers["www-authenticate"]
    assert "club:write" in denied.headers["www-authenticate"]
    assert await Meeting.objects.filter(pk=meeting.pk).aexists()
    assert not await ManagementAction.objects.aexists()
    refresh = renewed["refresh_token"]
    assert refresh != tokens["refresh_token"]
    response = await http.post(
        registered.revoke_url,
        data={"client_id": registered.client_id, "token": refresh, "token_type_hint": "refresh_token"},
    )
    assert response.status_code == 200
    response = await http.post(RESOURCE, json=DISCOVER, headers={"Authorization": f"Bearer {renewed['access_token']}"})
    assert response.status_code == 401
    response = await http.post(registered.token_url, data={**refresh_request, "refresh_token": refresh})
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


@pytest.fixture
def other_client():
    """A separately registered public client must not affect the issuing client's grant."""
    return OAuthClient.objects.create(name="Separate client", type=OAuthClient.Type.PUBLIC, redirect_uris=CALLBACK)


async def refresh_tokens(http, registered, tokens, **params: str):
    """Submit a refresh request through the token endpoint advertised at discovery."""
    return await http.post(
        registered.token_url,
        data={
            "grant_type": "refresh_token",
            "client_id": registered.client_id,
            "refresh_token": tokens["refresh_token"],
            **params,
        },
    )


async def test_reusing_a_spent_refresh_revokes_only_its_own_grant(
    application, http, registered, other_client, user, book_club
):
    """Even an earlier ancestor invalidates the latest pair, without impacting another consent."""
    original = await authorization_grant(application, http, registered, user, book_club, SCOPES)
    independent = await authorization_grant(application, http, registered, user, book_club, SCOPES)
    first = (await refresh_tokens(http, registered, original)).raise_for_status().json()
    spent = await MCPSpentRefreshToken.objects.aget()
    assert spent.token_hash == get_adapter().hash_token(original["refresh_token"])
    successor = await Token.objects.by_value(first["refresh_token"]).aget(type=Token.Type.REFRESH_TOKEN)
    assert spent.grant_id == successor.get_grant_id()
    foreign = await refresh_tokens(http, registered, original, client_id=other_client.pk)
    assert foreign.status_code == 400
    assert foreign.json()["error"] == "invalid_grant"
    latest = (await refresh_tokens(http, registered, first)).raise_for_status().json()
    replay = await refresh_tokens(http, registered, original)
    assert replay.status_code == 400
    assert replay.json()["error"] == "invalid_grant"
    for pair in (original, first, latest):
        response = await http.post(RESOURCE, json=DISCOVER, headers={"Authorization": f"Bearer {pair['access_token']}"})
        assert response.status_code == 401
    invalid = await refresh_tokens(http, registered, latest)
    assert invalid.status_code == 400
    assert invalid.json()["error"] == "invalid_grant"
    assert (await refresh_tokens(http, registered, independent)).status_code == 200


async def test_narrow_refresh_scope_applies_only_to_access_token(application, http, registered, user, book_club):
    """A later refresh without a scope still inherits both originally granted scopes."""
    original = await authorization_grant(application, http, registered, user, book_club, SCOPES)
    narrow = (await refresh_tokens(http, registered, original, scope="club:read")).raise_for_status().json()
    assert narrow["scope"].split() == ["club:read"]
    access = await Token.objects.by_value(narrow["access_token"]).aget(type=Token.Type.ACCESS_TOKEN)
    assert access.get_scopes() == ["club:read"]
    restored = (await refresh_tokens(http, registered, narrow)).raise_for_status().json()
    assert set(restored["scope"].split()) == set(SCOPES)
    access = await Token.objects.by_value(restored["access_token"]).aget(type=Token.Type.ACCESS_TOKEN)
    assert set(access.get_scopes()) == set(SCOPES)


@pytest.mark.parametrize(("credential", "hint"), [("access_token", "refresh_token"), ("refresh_token", "access_token")])
async def test_revocation_ignores_incorrect_hint(
    application, http, registered, other_client, user, book_club, credential, hint
):
    """A valid credential must still be revoked when the client supplies the other supported hint."""
    tokens = await authorization_grant(application, http, registered, user, book_club, SCOPES)
    params = {"token": tokens[credential], "token_type_hint": hint}
    foreign = await http.post(registered.revoke_url, data={**params, "client_id": other_client.pk})
    assert foreign.status_code == 200
    assert await Token.objects.by_value(tokens[credential]).aexists()
    response = await http.post(registered.revoke_url, data={**params, "client_id": registered.client_id})
    assert response.status_code == 200
    response = await http.post(RESOURCE, json=DISCOVER, headers={"Authorization": f"Bearer {tokens['access_token']}"})
    assert response.status_code == 401
    refresh = await refresh_tokens(http, registered, tokens)
    if credential == "refresh_token":
        assert refresh.status_code == 400
        assert refresh.json()["error"] == "invalid_grant"
    else:
        assert refresh.status_code == 200
