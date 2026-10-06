"""Real socket-free HTTP coverage of the official MCP transport and bearer boundary."""

from contextlib import asynccontextmanager
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from mcp.client._transport import TransportStreams

import httpx2
import pytest
from asgiref.sync import sync_to_async
from django.utils import timezone
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken
from starlette.responses import PlainTextResponse

from core.mcp_http import create_http_application
from core.models import BookClub, BookClubMembership, BookClubPoll, ManagementAction, User
from page_goblin import asgi

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]
TOKEN = "personal-test-credential-" + "x" * 40
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Accept": "application/json, text/event-stream"}
DISCOVER = {"jsonrpc": "2.0", "id": 1, "method": "discover", "params": {}}


async def website(scope, receive, send):
    """Stand in for Django without changing the MCP routing boundary."""
    await PlainTextResponse("website")(scope, receive, send)


@pytest.fixture
def configured(settings, user, book_club):
    """Use isolated real identities and concrete HTTP allowlists."""
    settings.MCP_BEARER_TOKEN = TOKEN
    settings.MCP_USERNAME = user.username
    settings.MCP_CLUB_ID = str(book_club.pk)
    settings.ALLOWED_HOSTS = ["testserver"]
    settings.MCP_ALLOWED_ORIGINS = ["https://allowed.example"]


@asynccontextmanager
async def http_application():
    """Enter the application's actual SDK lifespan, with no listening socket."""
    app = create_http_application(website)
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        yield http


@asynccontextmanager
async def protocol_client(http, mode):
    """Adapt the SDK's three-value transport context to its public Client interface."""

    @asynccontextmanager
    async def transport() -> AsyncIterator[TransportStreams]:
        async with streamable_http_client("http://testserver/mcp", http_client=http) as streams:
            yield streams[0], streams[1]

    http.headers.update(HEADERS)
    async with Client(transport(), mode=mode, cache=None) as client:
        yield client


@pytest.mark.parametrize("debug", [True, False])
@pytest.mark.parametrize("authorization", [None, "Bearer wrong", "Bearer short"])
async def test_auth_precedes_protocol(configured, settings, debug, authorization):
    """Discovery and tool requests cannot bypass bearer auth in either environment."""
    settings.DEBUG = debug
    async with http_application() as http:
        headers = {} if authorization is None else {"Authorization": authorization}
        for body in (DISCOVER, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {}}):
            response = await http.post("/mcp", json=body, headers=headers)
            assert response.status_code == 401
            assert response.headers["www-authenticate"].startswith("Bearer ")
            assert "resource_metadata" not in response.headers["www-authenticate"]
        http.cookies.set("token", TOKEN)
        response = await http.post(f"/mcp?token={TOKEN}", json=DISCOVER)
        assert response.status_code == 401


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("MCP_BEARER_TOKEN", ""),
        ("MCP_BEARER_TOKEN", "short"),
        ("MCP_USERNAME", ""),
        ("MCP_USERNAME", "missing"),
        ("MCP_CLUB_ID", "bad"),
        ("MCP_CLUB_ID", ""),
    ],
)
async def test_bad_configuration_is_closed(configured, settings, key, value):
    """Misconfiguration never turns authentication into anonymous access."""
    setattr(settings, key, value)
    headers = {**HEADERS, "Authorization": f"Bearer {value}"} if key == "MCP_BEARER_TOKEN" else HEADERS
    async with http_application() as http:
        assert (await http.post("/mcp", json=DISCOVER, headers=headers)).status_code == 401


@pytest.mark.parametrize("revocation", ["inactive", "demo", "membership"])
async def test_identity_reverified_each_request(configured, user, book_club, revocation):
    """An already used credential stops working immediately after revocation."""
    async with http_application() as http:
        assert (await http.post("/mcp", json=DISCOVER, headers=HEADERS)).status_code == 200
        if revocation == "membership":
            await BookClubMembership.objects.filter(user=user, book_club=book_club).adelete()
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
    """Use the real SDK security middleware, without trusting forwarded hosts."""
    async with http_application() as http:
        response = await http.post("/mcp", json=DISCOVER, headers={**HEADERS, **headers})
        assert response.status_code == status


async def test_empty_origin_and_wildcard_host_fail_closed(configured, settings):
    """Django wildcard hosts do not disable MCP DNS-rebinding protection."""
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
    """Only the exact MCP endpoint is protected; a slash preserves POST semantics."""
    async with http_application() as http:
        for path in ("/", "/clubs/", "/mcp-other", "/.well-known/oauth-authorization-server"):
            response = await http.get(path)
            assert response.text == "website"
        response = await http.post("/mcp/", json=DISCOVER, headers=HEADERS, follow_redirects=True)
        assert response.status_code == 200
        assert response.history[0].status_code == 307


@pytest.mark.parametrize("debug", [True, False])
@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_official_client_discovery_read_and_idempotent_write(configured, settings, user, book_club, mode, debug):
    """Bearer context reaches real tools; independent clients need no session affinity."""
    settings.DEBUG = debug
    settings.MCP_WRITES_ENABLED = True
    arguments = {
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
            "get_club_context",
            "inspect_polls",
            "inspect_meetings",
            "manage_poll",
            "manage_meeting",
            "search_titles",
            "inspect_reading_history",
            "manage_reading",
        }
        assert all(
            not ({"token", "user_id", "club_id", "approval"} & tool.input_schema["properties"].keys()) for tool in tools
        )
        context = await client.call_tool("get_club_context")
        assert not context.is_error, context.content
        assert book_club.name in str(context.structured_content)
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
async def test_http_resource_isolation_and_write_switch(configured, settings, other_user, poll, mode):
    """HTTP credentials neither reveal foreign objects nor bypass the write switch."""
    other_club = await sync_to_async(BookClub.objects.create_with_admin)(name="Secret club", admin_user=other_user)
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(book_club=other_club, title="Secret poll")
    settings.MCP_WRITES_ENABLED = False
    async with http_application() as http, protocol_client(http, mode) as client:
        result = await client.call_tool("inspect_polls")
        assert not result.is_error
        assert "Secret" not in str(result.structured_content)
        assert (await client.call_tool("inspect_polls", {"poll_id": str(poll.pk)})).is_error
        result = await client.call_tool(
            "manage_poll", {"command": {"operation": "cancel", "poll_id": str(poll.pk)}, "request_key": "disabled"}
        )
        assert result.is_error
        assert "disabled" in str(result.content)
    assert await ManagementAction.objects.acount() == 0


async def test_application_startup_never_loads_identity(configured):
    """Composition and SDK startup must work before deploy migrations are applied."""
    with patch("core.mcp_http.User.objects.filter") as query, patch("core.mcp_http.load_identity") as identity:
        async with http_application() as http:
            assert (await http.get("/clubs/")).text == "website"
        query.assert_not_called()
        identity.assert_not_called()


@pytest.mark.parametrize("debug", [True, False])
async def test_deployed_asgi_entry_serves_website_and_authenticated_mcp(configured, settings, book_club, debug):
    """Exercise the actual application entry point, not just the transport factory."""
    settings.DEBUG = debug
    settings.INTERNAL_IPS = []
    assert "/mcp" in {getattr(route, "path", None) for route in asgi.application.routes}
    app = asgi.create_application()
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver") as http,
    ):
        assert (await http.get("/ht/version/")).status_code == 200
        assert (await http.post("/mcp", json=DISCOVER)).status_code == 401
        async with protocol_client(http, "auto") as client:
            result = await client.call_tool("get_club_context")
            assert not result.is_error, result.content
            assert result.structured_content["club_id"] == str(book_club.pk)


async def test_required_scope_is_enforced(configured):
    """A valid principal without the personal scope still cannot invoke MCP."""
    token = AccessToken(token=TOKEN, subject="1", client_id="pagegoblin-personal", scopes=[])
    with patch("core.mcp_http.PersonalTokenVerifier.verify_token", new=AsyncMock(return_value=token)):
        async with http_application() as http:
            response = await http.post("/mcp", json=DISCOVER, headers=HEADERS)
            assert response.status_code == 403
            assert "insufficient_scope" in response.headers["www-authenticate"]
