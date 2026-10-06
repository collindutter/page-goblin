"""Plain MCP tools whose identity comes from the authenticated HTTP request."""

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from django.core.exceptions import PermissionDenied, ValidationError
from mcp import types
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError

from core import meeting_commands, poll_commands, reading_commands
from core.management_actions import ChangeRequest
from core.models import BookClub, BookClubPoll, BookClubRating, ManagementAction, Meeting, User
from core.services.book_catalog import CatalogUnavailableError
from core.services.book_catalog import search_titles as catalog_search_titles

if TYPE_CHECKING:
    from core.management_actions import ActionKind

IdentityLoader = Callable[[], tuple[User, BookClub]]


def load_identity(user_id: int, club_id: uuid.UUID) -> tuple[User, BookClub]:
    """Reload the startup identity and require an active, non-demo club member."""
    actor = User.objects.filter(pk=user_id, is_active=True, is_demo=False).first()
    club = BookClub.objects.filter(pk=club_id).first()
    if actor is None or club is None or not club.is_member(actor):
        message = "An active, non-demo member of the configured club is required."
        raise ToolError(message)
    return actor, club


def load_authenticated_identity() -> tuple[User, BookClub]:
    """Use only the principal established by HTTP authentication middleware."""
    token = get_access_token()
    try:
        user_id = int(token.subject or "") if token else 0
        club_id = uuid.UUID(str((token.claims or {}).get("book_club_id", ""))) if token else None
    except ValueError, TypeError:
        user_id, club_id = 0, None
    if not user_id or club_id is None:
        message = "MCP authentication is required."
        raise ToolError(message)
    return load_identity(user_id, club_id)


async def _call(
    identity_loader: IdentityLoader, operation: Callable[[User, BookClub], dict[str, object]]
) -> dict[str, object]:
    @sync_to_async(thread_sensitive=True)
    def invoke() -> dict[str, object]:
        actor, club = identity_loader()
        try:
            return operation(actor, club)
        except (PermissionDenied, PermissionError) as error:
            message = "Your current membership or role does not allow this operation."
            raise ToolError(message) from error
        except ValidationError as error:
            raise ToolError("; ".join(error.messages)) from error

    return await invoke()


def create_server(identity_loader: IdentityLoader = load_authenticated_identity) -> MCPServer:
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
        return await _call(identity_loader, lambda actor, club: club.get_management_context(actor))

    @server.tool(annotations=read)
    async def inspect_polls(poll_id: uuid.UUID | None = None, offset: int = 0) -> dict[str, object]:
        """Read visible polls in the configured club, optionally selecting one poll."""
        return await _call(
            identity_loader,
            lambda actor, club: BookClubPoll.objects.inspect_for_agent(club, actor, poll_id=poll_id, offset=offset),
        )

    @server.tool(annotations=read)
    async def inspect_meetings(
        meeting_id: uuid.UUID | None = None, proposal_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read meetings or proposals in the configured club."""
        return await _call(
            identity_loader,
            lambda actor, club: Meeting.objects.inspect_for_agent(
                club, actor, meeting_id=meeting_id, proposal_id=proposal_id, offset=offset
            ),
        )

    @server.tool(annotations=write)
    async def manage_poll(command: poll_commands.PollCommand, request_key: str) -> dict[str, object]:
        """Execute a poll operation directly. Reuse the request key and arguments only when retrying the same change."""
        return await _execute(identity_loader, "poll", command, request_key)

    @server.tool(annotations=write)
    async def manage_meeting(command: meeting_commands.MeetingCommand, request_key: str) -> dict[str, object]:
        """Execute a meeting/proposal operation directly. Use an explicit timezone for scheduling."""
        return await _execute(identity_loader, "meeting", command, request_key)

    @server.tool(
        annotations=types.ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
        )
    )
    async def search_titles(command: reading_commands.TitleSearch) -> dict[str, object]:
        """Read Open Library title candidates, with source keys/URLs; no local books are created."""
        await _call(identity_loader, lambda _actor, _club: {})
        try:
            result = await catalog_search_titles(command)
        except CatalogUnavailableError as error:
            raise ToolError(str(error)) from error
        return await _call(identity_loader, lambda _actor, _club: result)

    @server.tool(annotations=read)
    async def inspect_reading_history(book_id: uuid.UUID | None = None, offset: int = 0) -> dict[str, object]:
        """Read current and historical club books, own status and visible ratings; resolve a scoped book ID."""
        return await _call(
            identity_loader,
            lambda actor, club: BookClubRating.objects.inspect_for_agent(club, actor, book_id=book_id, offset=offset),
        )

    @server.tool(annotations=write)
    async def manage_reading(command: reading_commands.ReadingCommand, request_key: str) -> dict[str, object]:
        """Set your rating (club scale) or current-book progress; reuse identical arguments/key only for retries."""
        return await _execute(identity_loader, "reading", command, request_key)

    return server


async def _execute(
    identity_loader: IdentityLoader,
    kind: ActionKind,
    command: poll_commands.PollCommand | meeting_commands.MeetingCommand | reading_commands.ReadingCommand,
    request_key: str,
) -> dict[str, object]:
    return await _call(
        identity_loader,
        lambda actor, club: ManagementAction.objects.execute(
            actor,
            club,
            ChangeRequest(kind, command.model_dump(mode="json", exclude_unset=True, exclude_none=True)),
            request_key=request_key,
        ),
    )
