"""MCP tools scoped to the authenticated user's approved clubs."""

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
from mcp_auth.config import READ_SCOPE, WRITE_SCOPE

if TYPE_CHECKING:
    from mcp.server.auth.provider import AccessToken

    from core.management_actions import ActionKind

TokenLoader = Callable[[], "AccessToken | None"]
WRITE_TOOLS = frozenset({"manage_poll", "manage_meeting", "manage_reading"})


def load_identity(user_id: int, club_id: uuid.UUID) -> tuple[User, BookClub]:
    """Require current membership for an active, non-demo user."""
    actor = User.objects.filter(pk=user_id, is_active=True, is_demo=False).first()
    club = BookClub.objects.filter(pk=club_id).first()
    if actor is None or club is None or not club.is_member(actor):
        message = "An active, non-demo member of this club is required."
        raise ToolError(message)
    return actor, club


def _principal(token_loader: TokenLoader, required_scope: str) -> tuple[int, list[uuid.UUID]]:
    token = token_loader()
    if token is None:
        message = "MCP authentication is required."
        raise ToolError(message)
    if READ_SCOPE not in token.scopes or required_scope not in token.scopes:
        message = f"This connection requires {required_scope}. Reconnect and approve that permission."
        raise ToolError(message)
    club_ids = (token.claims or {}).get("club_ids")
    if not isinstance(club_ids, list):
        message = "MCP authentication is required."
        raise ToolError(message)
    try:
        user_id = int(token.subject or "")
        approved = [uuid.UUID(str(club_id)) for club_id in club_ids]
    except (ValueError, TypeError) as error:
        message = "MCP authentication is required."
        raise ToolError(message) from error
    return user_id, approved


def load_authenticated_identity(
    club_id: uuid.UUID, token_loader: TokenLoader = get_access_token, *, required_scope: str = READ_SCOPE
) -> tuple[User, BookClub]:
    """Intersect the grant's clubs and scopes with current membership."""
    user_id, approved = _principal(token_loader, required_scope)
    if club_id not in approved:
        message = "This connection is not authorized for that club."
        raise ToolError(message)
    return load_identity(user_id, club_id)


async def _call(
    token_loader: TokenLoader,
    club_id: uuid.UUID,
    operation: Callable[[User, BookClub], dict[str, object]],
    *,
    required_scope: str = READ_SCOPE,
) -> dict[str, object]:
    @sync_to_async(thread_sensitive=True)
    def invoke() -> dict[str, object]:
        actor, club = load_authenticated_identity(club_id, token_loader, required_scope=required_scope)
        try:
            return operation(actor, club)
        except (PermissionDenied, PermissionError) as error:
            message = "Your current membership or role does not allow this operation."
            raise ToolError(message) from error
        except ValidationError as error:
            raise ToolError("; ".join(error.messages)) from error

    return await invoke()


def _list_clubs(token_loader: TokenLoader) -> dict[str, object]:
    user_id, approved = _principal(token_loader, READ_SCOPE)
    actor = User.objects.filter(pk=user_id, is_active=True, is_demo=False).first()
    if actor is None:
        message = "An active, non-demo user is required."
        raise ToolError(message)
    return {
        "clubs": [
            {"club_id": str(club.pk), "name": club.name}
            for club in BookClub.objects.filter(pk__in=approved, members=actor).order_by("name", "pk")
        ]
    }


async def _search_titles(
    token_loader: TokenLoader, club_id: uuid.UUID, command: reading_commands.TitleSearch
) -> dict[str, object]:
    await _call(token_loader, club_id, lambda _actor, _club: {})
    try:
        result = await catalog_search_titles(command)
    except CatalogUnavailableError as error:
        raise ToolError(str(error)) from error
    return await _call(token_loader, club_id, lambda _actor, _club: result)


def create_server(token_loader: TokenLoader = get_access_token) -> MCPServer:
    """Expose domain operations without accepting caller-selected identities."""
    server = MCPServer("PageGoblin")
    read = types.ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
    write = types.ToolAnnotations(
        read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
    )

    @server.tool(annotations=read)
    async def list_clubs() -> dict[str, object]:
        """List approved clubs where you are still a member, before choosing a club_id."""
        return await sync_to_async(_list_clubs, thread_sensitive=True)(token_loader)

    @server.tool(annotations=read)
    async def get_club_context(club_id: uuid.UUID) -> dict[str, object]:
        """Read an approved club's management context for the current member."""
        return await _call(token_loader, club_id, lambda actor, club: club.get_management_context(actor))

    @server.tool(annotations=read)
    async def inspect_polls(club_id: uuid.UUID, poll_id: uuid.UUID | None = None, offset: int = 0) -> dict[str, object]:
        """Read visible polls in an approved club, optionally selecting one poll."""
        return await _call(
            token_loader,
            club_id,
            lambda actor, club: BookClubPoll.objects.inspect_for_agent(club, actor, poll_id=poll_id, offset=offset),
        )

    @server.tool(annotations=read)
    async def inspect_meetings(
        club_id: uuid.UUID, meeting_id: uuid.UUID | None = None, proposal_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read meetings or proposals in an approved club."""
        return await _call(
            token_loader,
            club_id,
            lambda actor, club: Meeting.objects.inspect_for_agent(
                club, actor, meeting_id=meeting_id, proposal_id=proposal_id, offset=offset
            ),
        )

    @server.tool(annotations=write)
    async def manage_poll(
        club_id: uuid.UUID, command: poll_commands.PollCommand, request_key: str
    ) -> dict[str, object]:
        """Execute a poll operation. Reuse the request key and arguments only when retrying the same change."""
        return await _execute(token_loader, club_id, "poll", command, request_key)

    @server.tool(annotations=write)
    async def manage_meeting(
        club_id: uuid.UUID, command: meeting_commands.MeetingCommand, request_key: str
    ) -> dict[str, object]:
        """Execute a meeting/proposal operation. Use an explicit timezone for scheduling."""
        return await _execute(token_loader, club_id, "meeting", command, request_key)

    @server.tool(
        annotations=types.ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
        )
    )
    async def search_titles(club_id: uuid.UUID, command: reading_commands.TitleSearch) -> dict[str, object]:
        """Read Open Library title candidates, with source keys/URLs; no local books are created."""
        return await _search_titles(token_loader, club_id, command)

    @server.tool(annotations=read)
    async def inspect_reading_history(
        club_id: uuid.UUID, book_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read current and historical club books, own status and visible ratings; resolve a scoped book ID."""
        return await _call(
            token_loader,
            club_id,
            lambda actor, club: BookClubRating.objects.inspect_for_agent(club, actor, book_id=book_id, offset=offset),
        )

    @server.tool(annotations=write)
    async def manage_reading(
        club_id: uuid.UUID, command: reading_commands.ReadingCommand, request_key: str
    ) -> dict[str, object]:
        """Set your rating (club scale) or current-book progress; reuse identical arguments/key only for retries."""
        return await _execute(token_loader, club_id, "reading", command, request_key)

    return server


async def _execute(
    token_loader: TokenLoader,
    club_id: uuid.UUID,
    kind: ActionKind,
    command: poll_commands.PollCommand | meeting_commands.MeetingCommand | reading_commands.ReadingCommand,
    request_key: str,
) -> dict[str, object]:
    return await _call(
        token_loader,
        club_id,
        lambda actor, club: ManagementAction.objects.execute(
            actor,
            club,
            ChangeRequest(kind, command.model_dump(mode="json", exclude_unset=True, exclude_none=True)),
            request_key=request_key,
        ),
        required_scope=WRITE_SCOPE,
    )
