"""Club bylaws through the MCP server (issue #588)."""

from __future__ import annotations

import pytest
from mcp import Client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken

from core.mcp_server import create_server
from core.models import BookClub

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]

BYLAWS = "No spoilers.\n\nBring snacks."


def _token_for(user, book_club) -> AccessToken:
    return AccessToken(
        token="test-access-token",
        subject=str(user.pk),
        client_id="test-client",
        scopes=["club:read"],
        claims={"book_club_id": str(book_club.pk)},
    )


async def _club_context(user, book_club) -> dict[str, object]:
    with auth_context_var.set(AuthenticatedUser(_token_for(user, book_club))):
        async with Client(create_server()) as client:
            result = await client.call_tool("get_club_context")
    assert not result.is_error
    assert result.structured_content is not None
    return result.structured_content


async def test_club_context_includes_bylaws(user, book_club):
    """Agents can read the club's bylaws with the rest of the club context."""
    await BookClub.objects.filter(pk=book_club.pk).aupdate(bylaws=BYLAWS)
    context = await _club_context(user, book_club)
    assert context["bylaws"] == BYLAWS


async def test_club_without_bylaws_returns_empty_text(user, book_club):
    """A club with no bylaws reports them as empty text, not a missing key."""
    context = await _club_context(user, book_club)
    assert context["bylaws"] == ""


async def test_regular_member_can_read_bylaws(other_user, book_club, other_membership):
    """Bylaws are for every member, not just admins."""
    await BookClub.objects.filter(pk=book_club.pk).aupdate(bylaws=BYLAWS)
    context = await _club_context(other_user, book_club)
    assert context["bylaws"] == BYLAWS
    assert context["can_manage"] is False
