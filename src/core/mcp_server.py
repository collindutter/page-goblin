"""Plain MCP tools bound to one operator and club; stdio is the only transport."""

import uuid
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from django.core.exceptions import PermissionDenied, ValidationError
from mcp import types
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from core import meeting_commands, poll_commands
from core.management_actions import ChangeRequest
from core.models import BookClub, BookClubPoll, ManagementAction, Meeting, User

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.management_actions import ActionKind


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
    """Expose domain operations, leaving agent orchestration to the caller."""
    server = MCPServer("PageGoblin")
    read = types.ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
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

    @server.tool(annotations=write)
    async def manage_poll(command: poll_commands.PollCommand, request_key: str) -> dict[str, object]:
        """Execute a poll operation directly. Reuse the request key and arguments only when retrying the same change."""
        return await _execute(user_id, club_id, "poll", command, request_key)

    @server.tool(annotations=write)
    async def manage_meeting(command: meeting_commands.MeetingCommand, request_key: str) -> dict[str, object]:
        """Execute a meeting/proposal operation directly. Use an explicit timezone for scheduling."""
        return await _execute(user_id, club_id, "meeting", command, request_key)

    return server


async def _execute(
    user_id: int,
    club_id: uuid.UUID,
    kind: ActionKind,
    command: poll_commands.PollCommand | meeting_commands.MeetingCommand,
    request_key: str,
) -> dict[str, object]:
    return await _call(
        user_id,
        club_id,
        lambda actor, club: ManagementAction.objects.execute(
            actor,
            club,
            ChangeRequest(kind, command.model_dump(mode="json", exclude_unset=True, exclude_none=True)),
            request_key=request_key,
        ),
    )
