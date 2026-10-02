"""Official MCP v2 protocol tests with real, isolated Django persistence."""

from __future__ import annotations

import io
from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from asgiref.sync import sync_to_async
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone
from mcp import Client, types
from mcp.shared.exceptions import MCPError

from core.mcp_server import create_server
from core.meeting_commands import MeetingCommand
from core.models import Book, BookClub, BookClubMembership, BookClubPoll, BookClubRole, ManagementAction, Meeting
from core.poll_commands import PollCommand

if TYPE_CHECKING:
    from typing import Literal

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


class Operator:
    """A fake client UI; it does not replicate any domain policy."""

    def __init__(self, action: Literal["accept", "decline", "cancel"] = "accept", *, confirm: bool = True) -> None:
        """Set the UI response to send and record requests for protocol assertions."""
        self.action: Literal["accept", "decline", "cancel"] = action
        self.confirm = confirm
        self.requests: list[types.ElicitRequestParams] = []

    async def __call__(self, context, params) -> types.ElicitResult:
        """Respond as the operator only after verifying no transaction spans the wait."""
        self.requests.append(params)
        assert not await sync_to_async(lambda: connection.in_atomic_block, thread_sensitive=True)()
        return types.ElicitResult(
            action=self.action, content={"confirm": self.confirm} if self.action == "accept" else None
        )


@pytest.fixture(params=["auto", "legacy"])
def client_mode(request):
    """Exercise modern multi-round-trip and legacy back-channel clients."""
    return request.param


@pytest.fixture
def writes(settings):
    """Enable changes explicitly; the transport cannot turn this switch on."""
    settings.MCP_WRITES_ENABLED = True


@pytest.fixture
def poll_request():
    """A valid create request encoded exactly as a real MCP client sends it."""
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


async def preview(client, poll_request):
    """Obtain a token through the protocol, not by bypassing the manager."""
    result = await client.call_tool("preview_poll_change", poll_request)
    assert not result.is_error, result.content
    return result.structured_content


async def test_discovery_uses_core_schema_and_hides_identity(user, book_club, client_mode):
    """Only seven bound tools are exposed, using the canonical command definitions."""
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == {
        "get_club_context",
        "inspect_polls",
        "inspect_meetings",
        "preview_poll_change",
        "preview_meeting_change",
        "apply_change",
        "inspect_change",
    }
    for tool in tools.values():
        assert not ({"user_id", "club_id", "actor", "club", "ctx", "approved"} & tool.input_schema["properties"].keys())
        assert tool.annotations is not None
        assert tool.annotations.open_world_hint is False
    assert set(tools["apply_change"].input_schema["properties"]) == {"token"}
    for name, command in (("preview_poll_change", PollCommand), ("preview_meeting_change", MeetingCommand)):
        schema = tools[name].input_schema
        assert schema["$defs"][command.__name__]["properties"] == command.model_json_schema()["properties"]
    assert tools["inspect_polls"].annotations is not None
    assert tools["apply_change"].annotations is not None
    assert tools["inspect_polls"].annotations.read_only_hint is True
    assert tools["apply_change"].annotations.destructive_hint is True
    assert tools["apply_change"].annotations.idempotent_hint is True


async def test_reads_are_club_scoped(user, book_club, other_user, poll, meeting, client_mode):
    """Neither lists nor foreign IDs expose another club's data."""
    other_club = await sync_to_async(BookClub.objects.create_with_admin)(name="Secret club", admin_user=other_user)
    await sync_to_async(BookClubPoll.objects.filter(pk=poll.pk).update)(book_club=other_club, title="Secret poll")
    await sync_to_async(Meeting.objects.filter(pk=meeting.pk).update)(
        book_club=other_club, meeting_location="Secret room"
    )
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode) as client:
        context = await client.call_tool("get_club_context")
        assert not context.is_error
        assert "Secret club" not in str(context.structured_content)
        for name, foreign_arg in (
            ("inspect_polls", {"poll_id": str(poll.pk)}),
            ("inspect_meetings", {"meeting_id": str(meeting.pk)}),
        ):
            result = await client.call_tool(name)
            assert not result.is_error
            assert "Secret" not in str(result.structured_content)
            assert (await client.call_tool(name, foreign_arg)).is_error


async def test_disabled_writes_fail_closed(user, book_club, poll_request, settings, client_mode):
    """Even preview and action lookup require the server-side opt-in."""
    settings.MCP_WRITES_ENABLED = False
    operator = Operator()
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=operator) as client:
        for name, arguments in (
            ("preview_poll_change", poll_request),
            ("inspect_change", {"token": "unknown"}),
            ("apply_change", {"token": "unknown"}),
        ):
            result = await client.call_tool(name, arguments)
            assert result.is_error
            assert "disabled" in str(result.content)
        assert not (await client.call_tool("get_club_context")).is_error
    assert operator.requests == []
    assert await ManagementAction.objects.acount() == 0
    assert await BookClubPoll.objects.acount() == 0


async def test_preview_creates_only_action_and_is_retryable(
    user, book_club, other_membership, poll_request, writes, client_mode
):
    """Persist the frozen preview, not polls, books, or notifications."""
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode) as client:
        first = await preview(client, poll_request)
        assert await preview(client, poll_request) == first
        receipt = await client.call_tool("inspect_change", {"token": first["token"]})
        assert receipt.structured_content == first
    async with Client(create_server(other_membership.user_id, book_club.pk), mode=client_mode) as client:
        for name in ("inspect_change", "apply_change"):
            assert (await client.call_tool(name, {"token": first["token"]})).is_error
    assert first["status"] == "pending"
    assert await ManagementAction.objects.acount() == 1
    assert await BookClubPoll.objects.acount() == 0
    assert await Book.objects.acount() == 0


async def test_accept_applies_once_with_exact_summary(user, book_club, poll_request, writes, client_mode):
    """Elicitation uses persisted text and a flat required boolean; replay uses the receipt."""
    operator = Operator()
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=operator) as client:
        action = await preview(client, poll_request)
        persisted = await ManagementAction.objects.aget(token=action["token"])
        args = {"token": action["token"]}
        result = await client.call_tool("apply_change", args)
        assert not result.is_error, result.content
        assert result.structured_content["status"] == "completed"
        assert (await client.call_tool("apply_change", args)).structured_content == result.structured_content
        assert (await client.call_tool("inspect_change", args)).structured_content == result.structured_content
    assert len(operator.requests) == 1
    request = operator.requests[0]
    assert isinstance(request, types.ElicitRequestFormParams)
    assert request.message == persisted.summary
    assert request.requested_schema["required"] == ["confirm"]
    assert set(request.requested_schema["properties"]) == {"confirm"}
    assert request.requested_schema["properties"]["confirm"]["type"] == "boolean"
    assert await BookClubPoll.objects.acount() == 1
    assert await Book.objects.acount() == 1


@pytest.mark.parametrize(
    ("action", "confirm", "status"),
    [
        ("decline", True, "rejected"),
        ("cancel", True, "pending"),
        ("accept", False, "rejected"),
    ],
)
async def test_nonapproval_never_changes_domain(
    user, book_club, poll_request, writes, action, confirm, status, client_mode
):
    """Decline, cancel, and an accepted false confirmation never execute the command."""
    operator = Operator(action, confirm=confirm)
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=operator) as client:
        proposal = await preview(client, poll_request)
        result = await client.call_tool("apply_change", {"token": proposal["token"]})
        assert not result.is_error
        assert result.structured_content["status"] == status
        if status == "rejected":
            await client.call_tool("apply_change", {"token": proposal["token"]})
            assert len(operator.requests) == 1
    assert (await ManagementAction.objects.aget(token=proposal["token"])).status == status
    assert await BookClubPoll.objects.acount() == 0
    assert await Book.objects.acount() == 0


async def test_unsupported_elicitation_fails_closed(user, book_club, poll_request, writes):
    """A client without elicitation support receives a useful error and no execution."""
    for mode, callback in (("legacy", None), ("auto", None)):
        async with Client(create_server(user.pk, book_club.pk), mode=mode, elicitation_callback=callback) as client:
            proposal = await preview(client, poll_request)
            try:
                result = await client.call_tool("apply_change", {"token": proposal["token"]})
            except MCPError:
                pass
            else:
                assert result.is_error
        assert (await ManagementAction.objects.aget(token=proposal["token"])).status == "pending"
    assert await BookClubPoll.objects.acount() == 0


async def test_elicitation_protocol_error_fails_closed(user, book_club, poll_request, writes, client_mode):
    """A callback protocol error is not approval."""

    async def broken(context, params) -> types.ErrorData:
        return types.ErrorData(code=-32603, message="Operator UI unavailable")

    async def malformed(context, params) -> types.ElicitResult:
        return types.ElicitResult(action="accept", content={"confirm": "true"})

    for callback in (broken, malformed):
        async with Client(
            create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=callback
        ) as client:
            proposal = await preview(client, poll_request)
            try:
                result = await client.call_tool("apply_change", {"token": proposal["token"]})
            except MCPError:
                pass
            else:
                assert result.is_error
        assert (await ManagementAction.objects.aget(token=proposal["token"])).status == "pending"
    assert await BookClubPoll.objects.acount() == 0


async def test_membership_revoked_during_confirmation(user, book_club, poll_request, writes, client_mode):
    """Reload identity after waiting; deletion cannot be bypassed with a cached actor."""

    async def revoke(context, params) -> types.ElicitResult:
        await BookClubMembership.objects.filter(user=user, book_club=book_club).adelete()
        return types.ElicitResult(action="accept", content={"confirm": True})

    async with Client(create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=revoke) as client:
        proposal = await preview(client, poll_request)
        assert (await client.call_tool("apply_change", {"token": proposal["token"]})).is_error
        for name in ("get_club_context", "inspect_polls", "inspect_meetings"):
            assert (await client.call_tool(name)).is_error
    assert (await ManagementAction.objects.aget(token=proposal["token"])).status == "pending"
    assert await BookClubPoll.objects.acount() == 0


async def test_role_revoked_during_confirmation(user, book_club, poll_request, writes, client_mode):
    """The domain manager revalidates current role before committing."""
    role = await BookClubRole.objects.aget(book_club=book_club, role_type=BookClubRole.RoleType.MEMBER)

    async def demote(context, params) -> types.ElicitResult:
        await BookClubMembership.objects.filter(user=user, book_club=book_club).aupdate(role=role)
        return types.ElicitResult(action="accept", content={"confirm": True})

    async with Client(create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=demote) as client:
        proposal = await preview(client, poll_request)
        result = await client.call_tool("apply_change", {"token": proposal["token"]})
        assert not result.is_error, result.content
        assert result.structured_content["status"] == "failed"
    assert await BookClubPoll.objects.acount() == 0


async def test_stale_preview_does_not_apply(user, book_club, poll, writes, client_mode):
    """A concurrent edit invalidates the persisted preview rather than executing stale intent."""

    async def edit(context, params) -> types.ElicitResult:
        await BookClubPoll.objects.filter(pk=poll.pk).aupdate(title="Concurrent edit")
        return types.ElicitResult(action="accept", content={"confirm": True})

    async with Client(create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=edit) as client:
        proposal = await preview(
            client, {"command": {"operation": "cancel", "poll_id": str(poll.pk)}, "request_key": "cancel"}
        )
        result = await client.call_tool("apply_change", {"token": proposal["token"]})
        assert not result.is_error, result.content
        assert result.structured_content["status"] == "stale"
    await poll.arefresh_from_db()
    assert poll.status == BookClubPoll.Status.DRAFT


async def test_meeting_preview_and_approval(user, book_club, meeting, writes, client_mode):
    """Meeting commands travel through the same preview and approval protocol."""
    operator = Operator()
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode, elicitation_callback=operator) as client:
        result = await client.call_tool(
            "preview_meeting_change",
            {
                "command": {"operation": "delete_meeting", "meeting_id": str(meeting.pk)},
                "request_key": "delete-meeting",
            },
        )
        assert not result.is_error, result.content
        assert await Meeting.objects.filter(pk=meeting.pk).aexists()
        result = await client.call_tool("apply_change", {"token": result.structured_content["token"]})
        assert not result.is_error, result.content
        assert result.structured_content["status"] == "completed"
    assert not await Meeting.objects.filter(pk=meeting.pk).aexists()


async def test_model_cannot_supply_approval(user, book_club, poll_request, writes, client_mode):
    """A model-supplied resolver argument cannot replace client elicitation."""
    async with Client(create_server(user.pk, book_club.pk), mode=client_mode) as client:
        proposal = await preview(client, poll_request)
        try:
            result = await client.call_tool(
                "apply_change",
                {"token": proposal["token"], "approval": {"action": "accept", "data": {"confirm": True}}},
            )
        except MCPError:
            pass
        else:
            assert result.is_error
    assert await BookClubPoll.objects.acount() == 0
    assert (await ManagementAction.objects.aget(token=proposal["token"])).status == "pending"


async def test_command_uses_stdio_and_protocol_exclusive_stdout(user, book_club, other_user):
    """Startup rejects invalid identities and wires only the official stdio runner."""
    stdout = io.StringIO()
    with patch("core.management.commands.mcp_server.create_server") as factory:
        await sync_to_async(call_command)("mcp_server", username=user.username, club=str(book_club.pk), stdout=stdout)
        factory.assert_called_once_with(user.pk, book_club.pk)
        factory.return_value.run.assert_called_once_with(transport="stdio")
        assert stdout.getvalue() == ""
        for username, club in (
            ("missing", str(book_club.pk)),
            (user.username, "not-a-uuid"),
            (other_user.username, str(book_club.pk)),
        ):
            with pytest.raises(CommandError):
                await sync_to_async(call_command)("mcp_server", username=username, club=club, stdout=stdout)
        assert factory.call_count == 1
        assert stdout.getvalue() == ""
