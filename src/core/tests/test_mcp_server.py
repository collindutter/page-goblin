"""Direct MCP operations through real modern and legacy clients, with no approval callbacks."""

from __future__ import annotations

from datetime import timedelta

import pytest
from asgiref.sync import sync_to_async
from django.utils import timezone
from mcp import Client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken

from core.club_settings_commands import ClubSettingsCommand
from core.mcp_server import create_server
from core.meeting_commands import MeetingCommand
from core.models import (
    Book,
    BookClub,
    BookClubMembership,
    BookClubPoll,
    BookClubRole,
    BookNote,
    ManagementAction,
    Meeting,
    MeetingRSVP,
)
from core.poll_commands import PollCommand
from core.recommendation_commands import RecommendationCommand

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


@pytest.fixture(params=["auto", "legacy"])
def client_mode(request):
    """Exercise both protocol paths without server-initiated interactions."""
    return request.param


@pytest.fixture
def authenticated_server(user, book_club):
    """Bind an in-process client to the same SDK context set by the HTTP middleware."""
    token = AccessToken(
        token="test-access-token",
        subject=str(user.pk),
        client_id="test-client",
        scopes=["club:read", "club:write"],
        claims={"book_club_id": str(book_club.pk)},
    )
    with auth_context_var.set(AuthenticatedUser(token)):
        yield create_server()


@pytest.fixture
def writes(settings):
    """Explicitly enable mutations in this test's isolated database."""
    settings.MCP_WRITES_ENABLED = True


@pytest.fixture
def poll_request():
    """Encode one intended create operation with a stable retry key."""
    return {
        "command": {
            "operation": "create",
            "title": "Protocol poll",
            "voting_type": "standard",
            "poll_opens_at": (timezone.now() + timedelta(days=1)).isoformat(),
            "poll_closes_at": (timezone.now() + timedelta(days=2)).isoformat(),
            "timezone": "UTC",
            "books": [{"title": "Protocol book", "author": "Author"}],
        },
        "request_key": "protocol-create",
    }


async def test_default_server_requires_authenticated_context(client_mode):
    """The deployed factory has no process-local fallback identity."""
    async with Client(create_server(), mode=client_mode) as client:
        result = await client.call_tool("get_club_context")
        assert result.is_error
        assert "authentication" in str(result.content).lower()


async def test_discovery_exposes_direct_domain_tools(authenticated_server, client_mode):
    """Only ordinary calls are exposed, with no identity, token or approval workflow arguments."""
    async with Client(authenticated_server, mode=client_mode) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == {
        "get_club_context",
        "inspect_polls",
        "inspect_meetings",
        "inspect_recommendations",
        "manage_poll",
        "manage_meeting",
        "manage_recommendation",
        "manage_club_settings",
    }
    for tool in tools.values():
        assert not (
            {"user_id", "club_id", "actor", "club", "ctx", "approval", "token"} & tool.input_schema["properties"].keys()
        )
    for name, command in (
        ("manage_poll", PollCommand),
        ("manage_meeting", MeetingCommand),
        ("manage_recommendation", RecommendationCommand),
        ("manage_club_settings", ClubSettingsCommand),
    ):
        schema = tools[name].input_schema
        assert schema["$defs"][command.__name__]["properties"] == command.model_json_schema()["properties"]
        assert set(schema["properties"]) == {"command", "request_key"}
        annotations = tools[name].annotations
        assert annotations is not None
        assert annotations.destructive_hint is True
        assert annotations.idempotent_hint is True
    assert tools["inspect_polls"].annotations is not None
    assert tools["inspect_polls"].annotations.read_only_hint is True


async def test_reads_and_writes_stay_club_scoped(authenticated_server, other_user, poll, meeting, writes, client_mode):
    """Foreign IDs neither expose nor mutate another club's objects."""
    other_club = await sync_to_async(BookClub.objects.create_with_admin)(name="Secret club", admin_user=other_user)
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(book_club=other_club, title="Secret poll")
    await Meeting.objects.filter(pk=meeting.pk).aupdate(book_club=other_club, meeting_location="Secret room")
    async with Client(authenticated_server, mode=client_mode) as client:
        context = await client.call_tool("get_club_context")
        assert not context.is_error
        assert "Secret" not in str(context.structured_content)
        for name, arguments in (
            ("inspect_polls", {"poll_id": str(poll.pk)}),
            ("inspect_meetings", {"meeting_id": str(meeting.pk)}),
        ):
            result = await client.call_tool(name)
            assert not result.is_error
            assert "Secret" not in str(result.structured_content)
            assert (await client.call_tool(name, arguments)).is_error
        for name, command in (
            ("manage_poll", {"operation": "cancel", "poll_id": str(poll.pk)}),
            ("manage_meeting", {"operation": "delete_meeting", "meeting_id": str(meeting.pk)}),
        ):
            result = await client.call_tool(name, {"command": command, "request_key": name})
            assert result.is_error
    assert await Meeting.objects.filter(pk=meeting.pk).aexists()
    await poll.arefresh_from_db()
    assert poll.status == "draft"
    assert await ManagementAction.objects.acount() == 0


async def test_meeting_reads_never_include_private_notes(
    authenticated_server, user, other_user, other_membership, book_club, meeting, client_mode
):
    """Members' private book notes, even the caller's own, are not exposed through MCP."""
    await sync_to_async(BookNote.objects.save_for)(book_club, meeting.book, user, "Caller private note")
    await sync_to_async(BookNote.objects.save_for)(book_club, meeting.book, other_user, "Other member private note")
    async with Client(authenticated_server, mode=client_mode) as client:
        for arguments in ({}, {"meeting_id": str(meeting.pk)}):
            result = await client.call_tool("inspect_meetings", arguments)
            assert not result.is_error
            assert "private note" not in str(result.structured_content)
            assert "private note" not in str(result.content)
        context = await client.call_tool("get_club_context")
        assert "private note" not in str(context.structured_content)


async def test_disabled_writes_keep_reads_available(authenticated_server, poll_request, settings, client_mode):
    """Removing approval orchestration does not remove the server's write switch."""
    settings.MCP_WRITES_ENABLED = False
    async with Client(authenticated_server, mode=client_mode) as client:
        result = await client.call_tool("manage_poll", poll_request)
        assert result.is_error
        assert "disabled" in str(result.content)
        assert not (await client.call_tool("get_club_context")).is_error
    assert await ManagementAction.objects.acount() == 0
    assert await BookClubPoll.objects.acount() == 0


async def test_create_executes_immediately_and_replays_receipt(authenticated_server, poll_request, writes, client_mode):
    """One ordinary call writes; the same key and payload never create a second poll."""
    async with Client(authenticated_server, mode=client_mode) as client:
        result = await client.call_tool("manage_poll", poll_request)
        assert not result.is_error, result.content
        assert result.structured_content["poll_id"]
        assert result.structured_content["request_key"] == poll_request["request_key"]
        assert await BookClubPoll.objects.acount() == 1
        repeated = await client.call_tool("manage_poll", poll_request)
        assert repeated.structured_content == result.structured_content
        altered = {**poll_request, "command": {**poll_request["command"], "title": "Different"}}
        assert (await client.call_tool("manage_poll", altered)).is_error
    assert await BookClubPoll.objects.acount() == 1
    assert await Book.objects.acount() == 1
    receipt = await ManagementAction.objects.aget()
    assert receipt.completed_at is not None
    assert receipt.result == result.structured_content


async def test_meeting_delete_needs_no_elicitation(authenticated_server, meeting, writes, client_mode):
    """Destructive operations use the same direct, idempotent interface."""
    arguments = {"command": {"operation": "delete_meeting", "meeting_id": str(meeting.pk)}, "request_key": "delete"}
    async with Client(authenticated_server, mode=client_mode) as client:
        result = await client.call_tool("manage_meeting", arguments)
        assert not result.is_error, result.content
        assert not await Meeting.objects.filter(pk=meeting.pk).aexists()
        assert (await client.call_tool("manage_meeting", arguments)).structured_content == result.structured_content
    assert await ManagementAction.objects.acount() == 1


async def test_role_revocation_blocks_direct_writes(
    authenticated_server, user, book_club, poll_request, writes, client_mode
):
    """A connected client cannot retain permissions after demotion."""
    role = await BookClubRole.objects.aget(book_club=book_club, role_type=BookClubRole.RoleType.MEMBER)
    async with Client(authenticated_server, mode=client_mode) as client:
        assert not (await client.call_tool("get_club_context")).is_error
        await BookClubMembership.objects.filter(user=user, book_club=book_club).aupdate(role=role)
        assert (await client.call_tool("manage_poll", poll_request)).is_error
    assert await BookClubPoll.objects.acount() == 0


async def test_membership_revocation_blocks_connected_client(
    authenticated_server, user, book_club, poll_request, writes, client_mode
):
    """Tool invocations reload membership instead of trusting connection-time identity."""
    async with Client(authenticated_server, mode=client_mode) as client:
        assert not (await client.call_tool("get_club_context")).is_error
        await BookClubMembership.objects.filter(user=user, book_club=book_club).adelete()
        assert (await client.call_tool("manage_poll", poll_request)).is_error
        assert (await client.call_tool("get_club_context")).is_error
    assert await ManagementAction.objects.acount() == 0


async def test_invalid_request_does_not_reserve_key(authenticated_server, poll_request, writes, client_mode):
    """Correcting an invalid command can reuse its key because no mutation committed."""
    invalid = {**poll_request, "command": {**poll_request["command"], "poll_opens_at": "2000-01-01T00:00:00+00:00"}}
    async with Client(authenticated_server, mode=client_mode) as client:
        assert (await client.call_tool("manage_poll", invalid)).is_error
        assert await ManagementAction.objects.acount() == 0
        assert not (await client.call_tool("manage_poll", poll_request)).is_error
    assert await BookClubPoll.objects.acount() == 1


async def test_regular_member_sets_and_reads_own_rsvp(
    authenticated_server, user, book_club, upcoming_meeting, other_user, other_membership, writes, client_mode
):
    """A member without meeting-management rights can answer for themselves and read everyone's answers."""
    role = await BookClubRole.objects.aget(book_club=book_club, role_type=BookClubRole.RoleType.MEMBER)
    await BookClubMembership.objects.filter(user=user, book_club=book_club).aupdate(role=role)
    await sync_to_async(MeetingRSVP.objects.set_response)(upcoming_meeting, other_user, "not_going")
    command = {"operation": "set_rsvp", "meeting_id": str(upcoming_meeting.pk), "rsvp": "going"}
    async with Client(authenticated_server, mode=client_mode) as client:
        result = await client.call_tool("manage_meeting", {"command": command, "request_key": "rsvp-going"})
        assert not result.is_error, result.content
        assert result.structured_content["your_rsvp"] == "going"
        detail = await client.call_tool("inspect_meetings", {"meeting_id": str(upcoming_meeting.pk)})
        assert not detail.is_error, detail.content
    assert detail.structured_content["your_rsvp"] == "going"
    assert detail.structured_content["rsvps"] == {"going": ["testuser"], "maybe": [], "not_going": ["otheruser"]}
    assert detail.structured_content["accepting_rsvps"] is True
    other = await MeetingRSVP.objects.aget(user=other_user)
    assert other.response == "not_going"


async def test_rsvp_for_past_meeting_is_rejected(authenticated_server, meeting, writes, client_mode):
    """A meeting that already happened can't take an RSVP through MCP either."""
    command = {"operation": "set_rsvp", "meeting_id": str(meeting.pk), "rsvp": "maybe"}
    async with Client(authenticated_server, mode=client_mode) as client:
        result = await client.call_tool("manage_meeting", {"command": command, "request_key": "late"})
    assert result.is_error
    assert "already happened" in str(result.content)
    assert not await MeetingRSVP.objects.aexists()
