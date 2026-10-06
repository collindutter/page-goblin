"""Exercise scoped MCP tools through modern and legacy protocol clients."""

from datetime import timedelta

import pytest
from asgiref.sync import sync_to_async
from django.utils import timezone
from mcp import Client
from mcp.server.auth.provider import AccessToken

from core.mcp_server import READ_SCOPE, WRITE_SCOPE, create_server
from core.meeting_commands import MeetingCommand
from core.models import Book, BookClub, BookClubMembership, BookClubPoll, BookClubRole, ManagementAction, Meeting, User
from core.poll_commands import PollCommand

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


@pytest.fixture(params=["auto", "legacy"])
def client_mode(request):
    """Run each assertion through both supported protocol paths."""
    return request.param


@pytest.fixture
def access_token(user, book_club):
    """Represent the verified HTTP principal, not a caller-selected tool argument."""
    return AccessToken(
        token="test",
        subject=str(user.pk),
        client_id="test-client",
        scopes=[READ_SCOPE, WRITE_SCOPE],
        claims={"club_ids": [str(book_club.pk)]},
    )


@pytest.fixture
def server(access_token, settings):
    """Inject only the transport principal; retain production authorization logic."""
    settings.MCP_WRITES_ENABLED = True
    return create_server(lambda: access_token)


@pytest.fixture
def poll_request(book_club):
    """One intended create operation with a stable retry key."""
    return {
        "club_id": str(book_club.pk),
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
    """No process-local identity is available without HTTP authentication."""
    async with Client(create_server(), mode=client_mode) as client:
        result = await client.call_tool("list_clubs")
        assert result.is_error
        assert "authentication" in str(result.content).lower()


async def test_discovery_exposes_club_selection_not_identity(server, client_mode):
    """Clients select an approved club, never a user or credential."""
    async with Client(server, mode=client_mode) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == {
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
    for name, tool in tools.items():
        properties = tool.input_schema["properties"]
        assert not ({"user_id", "actor", "token", "approval"} & properties.keys())
        if name != "list_clubs":
            assert "club_id" in tool.input_schema["required"]
    for name, command in (("manage_poll", PollCommand), ("manage_meeting", MeetingCommand)):
        schema = tools[name].input_schema
        assert schema["$defs"][command.__name__]["properties"] == command.model_json_schema()["properties"]
        assert set(schema["properties"]) == {"club_id", "command", "request_key"}
        annotations = tools[name].annotations
        assert annotations is not None
        assert annotations.destructive_hint is True
        assert annotations.idempotent_hint is True
    assert tools["inspect_polls"].annotations is not None
    assert tools["inspect_polls"].annotations.read_only_hint is True


async def test_clubs_intersect_consent_and_current_membership(
    server, access_token, user, other_user, book_club, client_mode
):
    """Membership alone does not grant a connection access; consent alone is insufficient too."""
    unapproved = await sync_to_async(BookClub.objects.create_with_admin)(name="Unapproved", admin_user=user)
    foreign = await sync_to_async(BookClub.objects.create_with_admin)(name="Foreign", admin_user=other_user)
    access_token.claims["club_ids"].append(str(foreign.pk))
    async with Client(server, mode=client_mode) as client:
        clubs = await client.call_tool("list_clubs")
        assert clubs.structured_content == {"clubs": [{"club_id": str(book_club.pk), "name": book_club.name}]}
        for club in (unapproved, foreign):
            result = await client.call_tool("get_club_context", {"club_id": str(club.pk)})
            assert result.is_error
        access_token.claims["club_ids"].append(str(unapproved.pk))
        assert not (await client.call_tool("get_club_context", {"club_id": str(unapproved.pk)})).is_error
        clubs = await client.call_tool("list_clubs")
        assert {club["club_id"] for club in clubs.structured_content["clubs"]} == {
            str(book_club.pk),
            str(unapproved.pk),
        }


async def test_reads_and_writes_stay_club_scoped(server, book_club, other_user, poll, meeting, client_mode):
    """Foreign object IDs neither expose nor mutate another club's objects."""
    other_club = await sync_to_async(BookClub.objects.create_with_admin)(name="Secret club", admin_user=other_user)
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(book_club=other_club, title="Secret poll")
    await Meeting.objects.filter(pk=meeting.pk).aupdate(book_club=other_club, meeting_location="Secret room")
    club_args = {"club_id": str(book_club.pk)}
    async with Client(server, mode=client_mode) as client:
        for name, arguments in (
            ("inspect_polls", {"poll_id": str(poll.pk)}),
            ("inspect_meetings", {"meeting_id": str(meeting.pk)}),
        ):
            result = await client.call_tool(name, club_args)
            assert not result.is_error
            assert "Secret" not in str(result.structured_content)
            assert (await client.call_tool(name, {**club_args, **arguments})).is_error
        for name, command in (
            ("manage_poll", {"operation": "cancel", "poll_id": str(poll.pk)}),
            ("manage_meeting", {"operation": "delete_meeting", "meeting_id": str(meeting.pk)}),
        ):
            assert (await client.call_tool(name, {**club_args, "command": command, "request_key": name})).is_error
    assert await Meeting.objects.filter(pk=meeting.pk).aexists()
    await poll.arefresh_from_db()
    assert poll.status == "draft"
    assert await ManagementAction.objects.acount() == 0


@pytest.mark.parametrize("restriction", ["scope", "switch"])
async def test_read_only_connection_cannot_write(
    server, access_token, book_club, poll_request, settings, client_mode, restriction
):
    """Both OAuth scopes and the deployment kill switch independently block mutations."""
    if restriction == "scope":
        access_token.scopes = [READ_SCOPE]
    else:
        settings.MCP_WRITES_ENABLED = False
    async with Client(server, mode=client_mode) as client:
        result = await client.call_tool("manage_poll", poll_request)
        assert result.is_error
        assert (WRITE_SCOPE if restriction == "scope" else "disabled") in str(result.content)
        assert not (await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})).is_error
    assert await ManagementAction.objects.acount() == 0
    assert await BookClubPoll.objects.acount() == 0


async def test_create_executes_immediately_and_replays_receipt(server, poll_request, client_mode):
    """One call writes; retrying its key and arguments does not duplicate the mutation."""
    async with Client(server, mode=client_mode) as client:
        result = await client.call_tool("manage_poll", poll_request)
        assert not result.is_error, result.content
        assert result.structured_content["poll_id"]
        repeated = await client.call_tool("manage_poll", poll_request)
        assert repeated.structured_content == result.structured_content
        altered = {**poll_request, "command": {**poll_request["command"], "title": "Different"}}
        assert (await client.call_tool("manage_poll", altered)).is_error
    assert await BookClubPoll.objects.acount() == 1
    assert await Book.objects.acount() == 1
    receipt = await ManagementAction.objects.aget()
    assert receipt.completed_at is not None
    assert receipt.result == result.structured_content


async def test_meeting_delete_needs_no_elicitation(server, book_club, meeting, client_mode):
    """Write consent permits direct, idempotent destructive operations."""
    arguments = {
        "club_id": str(book_club.pk),
        "command": {"operation": "delete_meeting", "meeting_id": str(meeting.pk)},
        "request_key": "delete",
    }
    async with Client(server, mode=client_mode) as client:
        result = await client.call_tool("manage_meeting", arguments)
        assert not result.is_error, result.content
        assert not await Meeting.objects.filter(pk=meeting.pk).aexists()
        assert (await client.call_tool("manage_meeting", arguments)).structured_content == result.structured_content
    assert await ManagementAction.objects.acount() == 1


@pytest.mark.parametrize("revocation", ["role", "membership", "inactive", "demo"])
async def test_permissions_are_rechecked(server, user, book_club, poll_request, client_mode, revocation):
    """A connected client cannot retain revoked domain permissions."""
    async with Client(server, mode=client_mode) as client:
        assert not (await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})).is_error
        if revocation == "role":
            role = await BookClubRole.objects.aget(book_club=book_club, role_type=BookClubRole.RoleType.MEMBER)
            await BookClubMembership.objects.filter(user=user, book_club=book_club).aupdate(role=role)
        elif revocation == "membership":
            await BookClubMembership.objects.filter(user=user, book_club=book_club).adelete()
        else:
            await User.objects.filter(pk=user.pk).aupdate(
                **{"is_active": False} if revocation == "inactive" else {"is_demo": True}
            )
        assert (await client.call_tool("manage_poll", poll_request)).is_error
        if revocation != "role":
            assert (await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})).is_error
    assert await BookClubPoll.objects.acount() == 0


@pytest.mark.parametrize("claims", [{}, {"club_ids": "bad"}, {"club_ids": ["bad"]}])
async def test_malformed_grant_fails_closed(server, access_token, claims, client_mode):
    """Malformed grants cannot widen access to all clubs."""
    access_token.claims = claims
    async with Client(server, mode=client_mode) as client:
        assert (await client.call_tool("list_clubs")).is_error


async def test_invalid_request_does_not_reserve_key(server, poll_request, client_mode):
    """Correcting an invalid command can reuse its uncommitted key."""
    invalid = {**poll_request, "command": {**poll_request["command"], "poll_opens_at": "2000-01-01T00:00:00+00:00"}}
    async with Client(server, mode=client_mode) as client:
        assert (await client.call_tool("manage_poll", invalid)).is_error
        assert await ManagementAction.objects.acount() == 0
        assert not (await client.call_tool("manage_poll", poll_request)).is_error
    assert await BookClubPoll.objects.acount() == 1
