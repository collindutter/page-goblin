"""Real HTTP transport with allauth tokens and independent user grants."""

import base64
import hashlib
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from allauth.idp.oidc.models import Client as OAuthClient
from allauth.idp.oidc.models import Token
from asgiref.sync import sync_to_async
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import Client as Browser
from django.urls import reverse
from django.utils import timezone
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken
from mcp.server.streamable_http_manager import DEFAULT_MAX_REQUEST_BODY_SIZE
from starlette.responses import PlainTextResponse

from core.mcp_http import create_http_application
from core.mcp_server import READ_SCOPE, WRITE_SCOPE
from core.models import BookClub, BookClubMembership, BookClubPoll, ManagementAction, User
from mcp_auth.models import Credential, Grant
from page_goblin import asgi

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mcp.client._transport import TransportStreams

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]
TOKEN = "http-test-credential-" + "x" * 40
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/json, text/event-stream"}
DISCOVER = {"jsonrpc": "2.0", "id": 1, "method": "discover", "params": {}}
RESOURCE = "https://pagegoblin.example/mcp"
METADATA = "https://pagegoblin.example/.well-known/oauth-protected-resource/mcp"


@pytest.fixture(scope="session")
def signing_key():
    """Generate a test-only secret, never reuse deployment credentials."""
    return (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        .decode()
    )


def issue_token(user, club_ids, *, value=TOKEN, scopes=None):
    """Persist a real allauth credential and matching approval for transport tests."""
    scopes = [READ_SCOPE, WRITE_SCOPE] if scopes is None else scopes
    client = OAuthClient.objects.create(
        name="Test MCP client",
        type=OAuthClient.Type.PUBLIC,
        scopes=f"{READ_SCOPE}\n{WRITE_SCOPE}",
        default_scopes=READ_SCOPE,
        grant_types="authorization_code\nrefresh_token",
        response_types="code",
        redirect_uris="https://client.example/callback",
    )
    grant = Grant.objects.create(user=user, client=client, club_ids=club_ids, scopes=scopes, resource=RESOURCE)
    token = Token(
        type=Token.Type.ACCESS_TOKEN,
        user=user,
        client=client,
        expires_at=timezone.now() + timedelta(minutes=10),
        data={"grant_id": str(grant.pk)},
    )
    token.set_value(value)
    token.set_scopes(scopes)
    token.set_resources([RESOURCE])
    token.save()
    Credential.objects.create(grant=grant, hash=token.hash, kind=token.type, expires_at=token.expires_at)
    return grant


@pytest.fixture
def configured(settings, user, book_club, signing_key):
    """Use real grants with canonical URLs and explicit HTTP allowlists."""
    settings.MCP_OAUTH_ISSUER = "https://pagegoblin.example"
    settings.MCP_RESOURCE_URL = RESOURCE
    settings.IDP_OIDC_PRIVATE_KEY = signing_key
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.MCP_ALLOWED_ORIGINS = ["https://allowed.example"]
    return issue_token(user, [str(book_club.pk)])


async def website(scope, receive, send):
    """Stand in for Django without changing the MCP routing boundary."""
    await PlainTextResponse("website")(scope, receive, send)


@asynccontextmanager
async def http_application():
    """Run the real SDK lifespan without a listening socket."""
    app = create_http_application(website)
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        yield http


@asynccontextmanager
async def protocol_client(http, mode, *, token=TOKEN):
    """Use the SDK's HTTP transport and public Client interface."""

    @asynccontextmanager
    async def transport() -> AsyncIterator[TransportStreams]:
        async with streamable_http_client("http://testserver/mcp", http_client=http) as streams:
            yield streams[0], streams[1]

    http.headers.update({**HEADERS, "Authorization": f"Bearer {token}"})
    async with Client(transport(), mode=mode, cache=None) as client:
        yield client


@pytest.mark.parametrize("debug", [True, False])
@pytest.mark.parametrize("authorization", [None, "Bearer wrong", "Bearer short"])
async def test_auth_precedes_protocol(configured, settings, debug, authorization):
    """Unauthenticated discovery and calls advertise OAuth instead of accepting cookies."""
    settings.DEBUG = debug
    async with http_application() as http:
        headers = {} if authorization is None else {"Authorization": authorization}
        for body in (DISCOVER, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {}}):
            response = await http.post("/mcp", json=body, headers=headers)
            assert response.status_code == 401
            assert f'resource_metadata="{METADATA}"' in response.headers["www-authenticate"]
        http.cookies.set("token", TOKEN)
        assert (await http.post(f"/mcp?token={TOKEN}", json=DISCOVER)).status_code == 401


async def test_resource_discovery_is_public_and_canonical(configured):
    """Metadata does not trust forwarded hosts or initially request write access."""
    async with http_application() as http:
        response = await http.get("/.well-known/oauth-protected-resource/mcp", headers={"Host": "evil.example"})
        assert response.status_code == 200
        assert response.json()["resource"] == RESOURCE
        assert response.json()["authorization_servers"] == ["https://pagegoblin.example"]
        assert response.json()["scopes_supported"] == [READ_SCOPE]
        assert response.json()["bearer_methods_supported"] == ["header"]


@pytest.mark.parametrize(
    ("key", "value"),
    [("MCP_OAUTH_ISSUER", ""), ("MCP_RESOURCE_URL", "https://wrong.example/mcp"), ("IDP_OIDC_PRIVATE_KEY", "")],
)
async def test_bad_configuration_is_closed(configured, settings, key, value):
    """Missing provider configuration does not break the website or open MCP."""
    setattr(settings, key, value)
    async with http_application() as http:
        assert (await http.get("/clubs/")).text == "website"
        assert (await http.post("/mcp", json=DISCOVER, headers=HEADERS)).status_code == 401


@pytest.mark.parametrize("revocation", ["inactive", "demo", "grant", "expired", "audience", "missing_audience"])
async def test_credentials_reverified_each_request(configured, user, revocation):
    """Previously accepted access stops immediately when its backing approval changes."""
    async with http_application() as http:
        assert (await http.post("/mcp", json=DISCOVER, headers=HEADERS)).status_code == 200
        if revocation == "grant":
            await sync_to_async(configured.revoke)()
        elif revocation == "expired":
            await Token.objects.aupdate(expires_at=timezone.now() - timedelta(seconds=1))
        elif revocation in {"audience", "missing_audience"}:
            token = await Token.objects.aget(type=Token.Type.ACCESS_TOKEN)
            token.set_resources(["https://wrong.example/mcp"] if revocation == "audience" else [])
            await token.asave()
        else:
            await User.objects.filter(pk=user.pk).aupdate(
                **{"is_active": False} if revocation == "inactive" else {"is_demo": True}
            )
        assert (await http.post("/mcp", json=DISCOVER, headers=HEADERS)).status_code == 401


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 200),
        ({"Host": "testserver:8123"}, 200),
        ({"Host": "evil.example"}, 421),
        ({"Host": "evil.example", "X-Forwarded-Host": "testserver"}, 421),
        ({"Origin": "https://allowed.example"}, 200),
        ({"Origin": "https://evil.example"}, 403),
    ],
)
async def test_host_and_origin_protection(configured, headers, status):
    """The SDK still enforces DNS-rebinding and browser-origin protections."""
    async with http_application() as http:
        assert (await http.post("/mcp", json=DISCOVER, headers={**HEADERS, **headers})).status_code == status


async def test_empty_origin_and_wildcard_host_fail_closed(configured, settings):
    """Wildcard Django hosts never disable MCP host checks."""
    settings.MCP_ALLOWED_ORIGINS = []
    async with http_application() as http:
        assert (await http.post("/mcp", json=DISCOVER, headers=HEADERS)).status_code == 200
        assert (
            await http.post("/mcp", json=DISCOVER, headers={**HEADERS, "Origin": "https://allowed.example"})
        ).status_code == 403
    settings.ALLOWED_HOSTS = ["*"]
    async with http_application() as http:
        assert (await http.post("/mcp", json=DISCOVER, headers=HEADERS)).status_code == 421


async def test_website_and_slash_routing(configured):
    """Only MCP is bearer-protected; the optional slash preserves POST semantics."""
    async with http_application() as http:
        for path in ("/", "/clubs/", "/mcp-other", "/.well-known/openid-configuration"):
            assert (await http.get(path)).text == "website"
        response = await http.post("/mcp/", json=DISCOVER, headers=HEADERS, follow_redirects=True)
        assert response.status_code == 200
        assert response.history[0].status_code == 307


@pytest.mark.parametrize("debug", [True, False])
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_official_client_read_and_idempotent_write(configured, settings, user, book_club, mode, debug):
    """Identity follows each token, while idempotency remains scoped to actor and club."""
    settings.DEBUG = debug
    settings.MCP_WRITES_ENABLED = True
    arguments = {
        "club_id": str(book_club.pk),
        "command": {
            "operation": "create",
            "title": "HTTP poll",
            "voting_type": "standard",
            "poll_opens_at": (timezone.now() + timedelta(days=1)).isoformat(),
            "poll_closes_at": (timezone.now() + timedelta(days=2)).isoformat(),
            "timezone": "UTC",
            "books": [{"title": "HTTP book", "author": "Author"}],
        },
        "request_key": "http-create",
    }
    async with http_application() as http, protocol_client(http, mode) as client:
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == {
            "list_clubs",
            "get_club_context",
            "inspect_polls",
            "inspect_meetings",
            "manage_poll",
            "manage_meeting",
            "search_titles",
            "inspect_reading_history",
            "manage_reading",
        }
        assert all(not ({"token", "user_id", "approval"} & tool.input_schema["properties"].keys()) for tool in tools)
        clubs = await client.call_tool("list_clubs")
        assert clubs.structured_content["clubs"][0]["club_id"] == str(book_club.pk)
        context = await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})
        assert not context.is_error, context.content
        result = await client.call_tool("manage_poll", arguments)
        assert not result.is_error, result.content
    async with http_application() as http, protocol_client(http, mode) as client:
        repeated = await client.call_tool("manage_poll", arguments)
        assert repeated.structured_content == result.structured_content
    assert await BookClubPoll.objects.acount() == 1
    receipt = await ManagementAction.objects.aget()
    assert receipt.user_id == user.pk
    assert receipt.book_club_id == book_club.pk


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_multiple_users_and_membership_revocation(configured, user, book_club, other_user, mode):
    """One deployment serves independent principals without cross-user state."""
    other_club = await sync_to_async(BookClub.objects.create_with_admin)(name="Other club", admin_user=other_user)
    other_token = secrets.token_urlsafe(32)
    await sync_to_async(issue_token)(other_user, [str(other_club.pk)], value=other_token)
    for value, allowed, forbidden in ((TOKEN, book_club, other_club), (other_token, other_club, book_club)):
        async with http_application() as http, protocol_client(http, mode, token=value) as client:
            listed = await client.call_tool("list_clubs")
            assert listed.structured_content == {"clubs": [{"club_id": str(allowed.pk), "name": allowed.name}]}
            assert (await client.call_tool("get_club_context", {"club_id": str(forbidden.pk)})).is_error
    await BookClubMembership.objects.filter(user=user, book_club=book_club).adelete()
    async with http_application() as http, protocol_client(http, mode) as client:
        assert (await client.call_tool("list_clubs")).structured_content == {"clubs": []}
        assert (await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})).is_error


@pytest.mark.parametrize("tool_name", ["manage_poll", "manage_meeting", "manage_reading"])
async def test_read_token_gets_write_scope_challenge(configured, user, book_club, tool_name):
    """Insufficient write scope is an HTTP OAuth challenge, not a successful tool response."""
    value = secrets.token_urlsafe(32)
    await sync_to_async(issue_token)(user, [str(book_club.pk)], value=value, scopes=[READ_SCOPE])
    headers = {**HEADERS, "Authorization": f"Bearer {value}"}
    body = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool_name, "arguments": {}}}
    async with http_application() as http:
        assert (await http.post("/mcp", json=DISCOVER, headers=headers)).status_code == 200
        response = await http.post("/mcp", json=body, headers=headers)
        assert response.status_code == 403
        assert f'scope="{READ_SCOPE} {WRITE_SCOPE}"' in response.headers["www-authenticate"]
        assert f'resource_metadata="{METADATA}"' in response.headers["www-authenticate"]
        response = await http.post("/mcp", content=b"x" * (DEFAULT_MAX_REQUEST_BODY_SIZE + 1), headers=headers)
        assert response.status_code == 413
    assert await ManagementAction.objects.acount() == 0


async def test_application_startup_never_loads_tokens(configured):
    """Composition must work before deploy migrations are applied."""
    with patch("mcp_auth.tokens.Token.objects.select_related") as query:
        async with http_application() as http:
            assert (await http.get("/clubs/")).text == "website"
        query.assert_not_called()


@pytest.mark.parametrize("debug", [True, False])
async def test_deployed_asgi_entry(configured, settings, book_club, debug):
    """Exercise Django and MCP through the actual deployment factory."""
    settings.DEBUG = debug
    settings.INTERNAL_IPS = []
    app = asgi.create_application()
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        assert (await http.get("/ht/version/")).status_code == 200
        assert (await http.post("/mcp", json=DISCOVER)).status_code == 401
        async with protocol_client(http, "auto") as client:
            result = await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})
            assert not result.is_error, result.content
            assert result.structured_content["club_id"] == str(book_club.pk)


def authorize_browser(user, book_club, oauth_client):
    """Obtain credentials from real browser consent and PKCE exchange."""
    browser = Browser()
    browser.force_login(user)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    parameters = {
        "client_id": oauth_client.pk,
        "redirect_uri": oauth_client.redirect_uris,
        "response_type": "code",
        "scope": READ_SCOPE,
        "resource": RESOURCE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": secrets.token_urlsafe(32),
    }
    consent = browser.get(reverse("idp:oidc:authorization"), parameters)
    assert consent.status_code == 200, consent.content
    approved = browser.post(
        reverse("idp:oidc:authorization"),
        {
            "request": consent.context["form"]["request"].value(),
            "action": "grant",
            "clubs": [str(book_club.pk)],
            "scopes": [READ_SCOPE],
        },
    )
    assert approved.status_code == 302, approved.content
    callback = parse_qs(urlsplit(approved["Location"]).query)
    assert callback["state"] == [parameters["state"]]
    exchanged = browser.post(
        reverse("idp:oidc:token"),
        {
            "grant_type": "authorization_code",
            "client_id": oauth_client.pk,
            "code": callback["code"][0],
            "code_verifier": verifier,
            "redirect_uri": oauth_client.redirect_uris,
            "resource": RESOURCE,
        },
    )
    assert exchanged.status_code == 200, exchanged.content
    return browser, exchanged.json()


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_browser_consent_to_mcp_then_revoke(configured, user, book_club, mode):
    """Endpoint-issued credentials, not fixture tokens, authenticate real MCP calls."""
    oauth_client = await OAuthClient.objects.aget(pk=configured.client_id)
    browser, payload = await sync_to_async(authorize_browser)(user, book_club, oauth_client)
    async with http_application() as http, protocol_client(http, mode, token=payload["access_token"]) as client:
        listed = await client.call_tool("list_clubs")
        assert listed.structured_content == {"clubs": [{"club_id": str(book_club.pk), "name": book_club.name}]}
        result = await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})
        assert not result.is_error, result.content
        assert result.structured_content["club_id"] == str(book_club.pk)
    revoked = await sync_to_async(browser.post)(
        reverse("idp:oidc:revoke"),
        {
            "client_id": oauth_client.pk,
            "token": payload["refresh_token"],
        },
    )
    assert revoked.status_code == 200
    async with http_application() as http:
        headers = {**HEADERS, "Authorization": f"Bearer {payload['access_token']}"}
        assert (await http.post("/mcp", json=DISCOVER, headers=headers)).status_code == 401


async def test_required_scope_middleware(configured):
    """The transport also refuses a verifier result missing its required read scope."""
    token = AccessToken(token=TOKEN, subject="1", client_id="client", scopes=[])
    with patch("core.mcp_http.OAuthTokenVerifier.verify_token", new=AsyncMock(return_value=token)):
        async with http_application() as http:
            response = await http.post("/mcp", json=DISCOVER, headers=HEADERS)
            assert response.status_code == 403
            assert "insufficient_scope" in response.headers["www-authenticate"]
