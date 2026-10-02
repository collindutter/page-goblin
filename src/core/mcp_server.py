"""Personal MCP tools bound to one operator and club; stdio is the only transport."""

import uuid
from typing import TYPE_CHECKING, Annotated

from asgiref.sync import sync_to_async
from django.core.exceptions import PermissionDenied, ValidationError
from mcp import types
from mcp.server import MCPServer, mcpserver
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict

from core import meeting_commands, poll_commands
from core.management_actions import ChangeRequest
from core.models import BookClub, BookClubPoll, ManagementAction, Meeting, User

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.management_actions import ActionKind


class Confirmation(BaseModel):
    """A required operator confirmation, never an argument supplied by the model."""

    model_config = ConfigDict(extra="forbid", strict=True)
    confirm: bool


def load_identity(user_id: int, club_id: uuid.UUID) -> tuple[User, BookClub]:
    """Reload the startup identity and require an active, non-demo club member."""
    actor = User.objects.filter(pk=user_id, is_active=True, is_demo=False).first()
    club = BookClub.objects.filter(pk=club_id).first()
    if actor is None or club is None or not club.is_member(actor):
        message = "An active, non-demo member of the configured club is required."
        raise ToolError(message)
    return actor, club


async def _call(
    user_id: int, club_id: uuid.UUID, operation: Callable[[User, BookClub], dict[str, object]]
) -> dict[str, object]:
    """Run one domain operation with fresh identity, outside the event loop."""

    @sync_to_async(thread_sensitive=True)
    def invoke() -> dict[str, object]:
        actor, club = load_identity(user_id, club_id)
        try:
            return operation(actor, club)
        except (PermissionDenied, PermissionError) as error:
            message = "Your current membership or role does not allow this operation."
            raise ToolError(message) from error
        except ValidationError as error:
            raise ToolError("; ".join(error.messages)) from error

    return await invoke()


def create_server(user_id: int, club_id: uuid.UUID) -> MCPServer:
    """Create the official MCP v2 server with identity fixed outside tool arguments."""
    server = MCPServer("PageGoblin")
    read = types.ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
    preview = types.ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
    write = types.ToolAnnotations(
        read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
    )

    @server.tool(annotations=read)
    async def get_club_context() -> dict[str, object]:
        """Read the configured club's management context for the current member."""
        return await _call(user_id, club_id, lambda actor, club: club.get_management_context(actor))

    @server.tool(annotations=read)
    async def inspect_polls(poll_id: uuid.UUID | None = None, offset: int = 0) -> dict[str, object]:
        """Read visible polls in the configured club, optionally selecting one poll."""
        return await _call(
            user_id,
            club_id,
            lambda actor, club: BookClubPoll.objects.inspect_for_agent(club, actor, poll_id=poll_id, offset=offset),
        )

    @server.tool(annotations=read)
    async def inspect_meetings(
        meeting_id: uuid.UUID | None = None, proposal_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read meetings or proposals in the configured club."""
        return await _call(
            user_id,
            club_id,
            lambda actor, club: Meeting.objects.inspect_for_agent(
                club, actor, meeting_id=meeting_id, proposal_id=proposal_id, offset=offset
            ),
        )

    @server.tool(annotations=preview)
    async def preview_poll_change(command: poll_commands.PollCommand, request_key: str) -> dict[str, object]:
        """Persist a validated poll preview without executing it; reuse a key only for identical requests."""
        return await _propose(user_id, club_id, "poll", command, request_key)

    @server.tool(annotations=preview)
    async def preview_meeting_change(command: meeting_commands.MeetingCommand, request_key: str) -> dict[str, object]:
        """Persist a validated meeting preview without executing it; approval is a separate operator interaction."""
        return await _propose(user_id, club_id, "meeting", command, request_key)

    @server.tool(annotations=read)
    async def inspect_change(token: str) -> dict[str, object]:
        """Read your persisted preview or terminal receipt (requires enabled writes)."""
        return await _call(
            user_id,
            club_id,
            lambda actor, club: ManagementAction.objects.get_for_actor(actor, club, token).as_preview(),
        )

    async def confirm_change(token: str) -> mcpserver.Elicit[Confirmation] | mcpserver.ElicitationResult[Confirmation]:
        action = await _call(
            user_id,
            club_id,
            lambda actor, club: ManagementAction.objects.get_for_actor(actor, club, token).as_preview(),
        )
        if action["status"] != ManagementAction.Status.PENDING:
            return mcpserver.AcceptedElicitation(data=Confirmation(confirm=False))
        return mcpserver.Elicit(str(action["summary"]), Confirmation)

    @server.tool(annotations=write)
    async def apply_change(
        token: str,
        approval: Annotated[mcpserver.ElicitationResult[Confirmation], mcpserver.Resolve(confirm_change)],
    ) -> dict[str, object]:
        """Ask the operator to approve the persisted summary, then apply once with fresh permissions."""
        return await _apply_change(user_id, club_id, token, approval)

    return server


async def _propose(
    user_id: int,
    club_id: uuid.UUID,
    kind: ActionKind,
    command: poll_commands.PollCommand | meeting_commands.MeetingCommand,
    request_key: str,
) -> dict[str, object]:
    return await _call(
        user_id,
        club_id,
        lambda actor, club: ManagementAction.objects.propose(
            actor,
            club,
            ChangeRequest(kind, command.model_dump(mode="json", exclude_unset=True, exclude_none=True)),
            request_key=request_key,
        ).as_preview(),
    )


async def _apply_change(
    user_id: int,
    club_id: uuid.UUID,
    token: str,
    response: mcpserver.ElicitationResult[Confirmation],
) -> dict[str, object]:
    """Wait without a transaction, then recheck identity and resolve through the manager."""
    action = await _call(
        user_id,
        club_id,
        lambda actor, club: ManagementAction.objects.get_for_actor(actor, club, token).as_preview(),
    )
    if action["status"] != ManagementAction.Status.PENDING:
        return action
    if response.action == "cancel":
        return await _call(
            user_id,
            club_id,
            lambda actor, club: ManagementAction.objects.get_for_actor(actor, club, token).as_preview(),
        )
    approve = response.action == "accept" and response.data is not None and response.data.confirm is True
    if response.action not in {"accept", "decline"}:
        message = "No explicit operator response was received. Nothing was changed."
        raise ToolError(message)

    def resolve(actor: User, club: BookClub) -> dict[str, object]:
        ManagementAction.objects.resolve(actor, club, token, approve=approve)
        return ManagementAction.objects.get_for_actor(actor, club, token).as_preview()

    # Fresh identity after the operator wait; the manager revalidates state atomically.
    return await _call(user_id, club_id, resolve)
