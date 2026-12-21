"""Plain MCP tools whose identity comes from the authenticated HTTP request."""

import uuid
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from django.core.exceptions import PermissionDenied, ValidationError
from mcp import types
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request

from core import club_settings_commands, meeting_commands, poll_commands, recommendation_commands
from core.management_actions import ChangeRequest
from core.mcp_oauth import SCOPES
from core.models import BookClub, BookClubPoll, BookRecommendation, ManagementAction, Meeting, User

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.management_actions import ActionKind

READ_SCOPE = "club:read"
WRITE_SCOPE = "club:write"
SCOPE_CHALLENGE = "pagegoblin.scope_challenge"


def load_identity(user_id: int, club_id: uuid.UUID) -> tuple[User, BookClub]:
    """Reload the grant identity and require an active, non-demo club member."""
    actor = User.objects.filter(pk=user_id, is_active=True, is_demo=False).first()
    club = BookClub.objects.filter(pk=club_id).first()
    if actor is None or club is None or not club.is_member(actor):
        message = "An active, non-demo member of the authorized club is required."
        raise ToolError(message)
    return actor, club


def load_authenticated_identity(ctx: Context, required_scope: str) -> tuple[User, BookClub]:
    """Use only the principal established by HTTP authentication middleware."""
    token = get_access_token()
    if token is None:
        message = "MCP authentication is required."
        raise ToolError(message)
    if required_scope not in token.scopes:
        request = ctx.request_context.request
        if isinstance(request, Request):
            # Retain existing grants during step-up; never reflect client-supplied scopes into headers.
            request.scope[SCOPE_CHALLENGE] = " ".join(s for s in SCOPES if s == required_scope or s in token.scopes)
        message = f"Missing OAuth scope: {required_scope}."
        raise ToolError(message)
    try:
        user_id = int(token.subject or "")
        club_id = uuid.UUID(str((token.claims or {}).get("book_club_id", "")))
    except ValueError, TypeError:
        user_id, club_id = 0, None
    if not user_id or club_id is None:
        message = "MCP authentication is required."
        raise ToolError(message)
    return load_identity(user_id, club_id)


async def _call(
    ctx: Context, required_scope: str, operation: Callable[[User, BookClub], dict[str, object]]
) -> dict[str, object]:
    @sync_to_async(thread_sensitive=True)
    def invoke() -> dict[str, object]:
        actor, club = load_authenticated_identity(ctx, required_scope)
        try:
            return operation(actor, club)
        except (PermissionDenied, PermissionError) as error:
            message = "Your current membership or role does not allow this operation."
            raise ToolError(message) from error
        except ValidationError as error:
            raise ToolError("; ".join(error.messages)) from error

    return await invoke()


def create_server() -> MCPServer:
    """Expose domain operations, leaving agent orchestration to the caller."""
    server = MCPServer("PageGoblin")
    read = types.ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
    write = types.ToolAnnotations(
        read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
    )

    @server.tool(annotations=read)
    async def get_club_context(ctx: Context) -> dict[str, object]:
        """Read the authorized club's management context for the current member, including its bylaws and settings."""
        return await _call(ctx, READ_SCOPE, lambda actor, club: club.get_management_context(actor))

    @server.tool(annotations=read)
    async def inspect_polls(ctx: Context, poll_id: uuid.UUID | None = None, offset: int = 0) -> dict[str, object]:
        """Read visible polls in the authorized club, optionally selecting one poll."""
        return await _call(
            ctx,
            READ_SCOPE,
            lambda actor, club: BookClubPoll.objects.inspect_for_agent(club, actor, poll_id=poll_id, offset=offset),
        )

    @server.tool(annotations=read)
    async def inspect_meetings(
        ctx: Context, meeting_id: uuid.UUID | None = None, proposal_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read meetings (with every member's RSVP and your own) or proposals in the authorized club."""
        return await _call(
            ctx,
            READ_SCOPE,
            lambda actor, club: Meeting.objects.inspect_for_agent(
                club, actor, meeting_id=meeting_id, proposal_id=proposal_id, offset=offset
            ),
        )

    @server.tool(annotations=read)
    async def inspect_recommendations(
        ctx: Context, book_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read the club's "if you liked this, try that" book recommendations, optionally for one club book.

        Also lists the club's reads (books it has had as its current book), which are the books that can get
        recommendations.
        """
        return await _call(
            ctx,
            READ_SCOPE,
            lambda actor, club: BookRecommendation.objects.inspect_for_agent(
                club, actor, book_id=book_id, offset=offset
            ),
        )

    @server.tool(annotations=write)
    async def manage_poll(ctx: Context, command: poll_commands.PollCommand, request_key: str) -> dict[str, object]:
        """Execute a poll operation directly. Reuse the request key and arguments only when retrying the same change."""
        return await _execute(ctx, "poll", command, request_key)

    @server.tool(annotations=write)
    async def manage_meeting(
        ctx: Context, command: meeting_commands.MeetingCommand, request_key: str
    ) -> dict[str, object]:
        """Execute a meeting/proposal operation directly. Use an explicit timezone for scheduling.

        Any member may answer an upcoming meeting for themselves with set_rsvp (going, maybe or not_going).
        """
        return await _execute(ctx, "meeting", command, request_key)

    @server.tool(annotations=write)
    async def manage_recommendation(
        ctx: Context, command: recommendation_commands.RecommendationCommand, request_key: str
    ) -> dict[str, object]:
        """Recommend a book to readers of a club book, or remove a recommendation (yours, or any as a club admin)."""
        return await _execute(ctx, "recommendation", command, request_key)

    @server.tool(annotations=write)
    async def manage_club_settings(
        ctx: Context, command: club_settings_commands.ClubSettingsCommand, request_key: str
    ) -> dict[str, object]:
        """Change the club's name, bylaws or settings (club admins only). Only the fields given change.

        Bylaws replace the whole text (Markdown); read them with get_club_context first to edit part of them.
        """
        return await _execute(ctx, "settings", command, request_key)

    return server


async def _execute(
    ctx: Context,
    kind: ActionKind,
    command: poll_commands.PollCommand
    | meeting_commands.MeetingCommand
    | recommendation_commands.RecommendationCommand
    | club_settings_commands.ClubSettingsCommand,
    request_key: str,
) -> dict[str, object]:
    return await _call(
        ctx,
        WRITE_SCOPE,
        lambda actor, club: ManagementAction.objects.execute(
            actor,
            club,
            ChangeRequest(kind, command.model_dump(mode="json", exclude_unset=True, exclude_none=True)),
            request_key=request_key,
        ),
    )
