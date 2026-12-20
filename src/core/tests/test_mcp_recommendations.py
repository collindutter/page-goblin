"""Book recommendations through the MCP tools, end to end with a real client."""

from __future__ import annotations

import pytest
from asgiref.sync import sync_to_async
from mcp import Client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from pydantic import ValidationError

from core.mcp_server import create_server
from core.models import Book, BookClub, BookRecommendation, ManagementAction
from core.recommendation_commands import RecommendationCommand

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


def _token(user, book_club, scopes=("club:read", "club:write")) -> AccessToken:
    return AccessToken(
        token="test-access-token",
        subject=str(user.pk),
        client_id="test-client",
        scopes=list(scopes),
        claims={"book_club_id": str(book_club.pk)},
    )


@pytest.fixture
def writes(settings):
    """Enable MCP writes for this test."""
    settings.MCP_WRITES_ENABLED = True


@pytest.fixture
def read_book(book_club, book, second_book, user):
    """A book the club has finished reading."""
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    return book


@pytest.fixture
def as_user(user, book_club):
    """A server acting as the club admin `user`."""
    with auth_context_var.set(AuthenticatedUser(_token(user, book_club))):
        yield create_server()


@pytest.fixture
def as_member(other_user, other_membership, book_club):
    """A server acting as the ordinary member `other_user`."""
    with auth_context_var.set(AuthenticatedUser(_token(other_user, book_club))):
        yield create_server()


def _recommend_request(book_id, title="Piranesi", key="rec-1", **extra: str) -> dict[str, object]:
    return {
        "command": {
            "operation": "recommend",
            "book_id": str(book_id),
            "title": title,
            "author": "Susanna Clarke",
            **extra,
        },
        "request_key": key,
    }


async def test_recommend_then_inspect(as_member, read_book, other_user, writes):
    """A member recommends a book; the read tool lists it with who recommended it."""
    async with Client(as_member) as client:
        result = await client.call_tool(
            "manage_recommendation", _recommend_request(read_book.pk, reason="Same dreamy mood")
        )
        assert not result.is_error, result.content
        assert result.structured_content["title"] == "Piranesi"
        assert result.structured_content["recommended_by"] == other_user.username
        listed = await client.call_tool("inspect_recommendations", {"book_id": str(read_book.pk)})
        assert not listed.is_error, listed.content
        recs = listed.structured_content["recommendations"]
        assert [r["title"] for r in recs] == ["Piranesi"]
        assert recs[0]["reason"] == "Same dreamy mood"
        reads = listed.structured_content["club_reads"]
        assert {r["book_id"]: r["recommendation_count"] for r in reads}[str(read_book.pk)] == 1
    rec = await BookRecommendation.objects.select_related("recommended_by_user").aget()
    assert rec.recommended_by_user == other_user


async def test_retry_replays_and_does_not_duplicate(as_member, read_book, writes):
    """The same key and payload return the first result; a different payload under the key is refused."""
    async with Client(as_member) as client:
        first = await client.call_tool("manage_recommendation", _recommend_request(read_book.pk))
        again = await client.call_tool("manage_recommendation", _recommend_request(read_book.pk))
        assert again.structured_content == first.structured_content
        changed = await client.call_tool("manage_recommendation", _recommend_request(read_book.pk, title="Other"))
        assert changed.is_error
    assert await BookRecommendation.objects.acount() == 1
    assert await ManagementAction.objects.filter(kind="recommendation").acount() == 1


async def test_same_rules_as_book_page(as_member, read_book, second_book, user, book_club, writes):
    """Repeat titles, the club book itself and books the club hasn't read are refused."""
    unread = await Book.objects.acreate(title="Never Read", author="Nobody")
    async with Client(as_member) as client:
        assert not (await client.call_tool("manage_recommendation", _recommend_request(read_book.pk))).is_error
        repeat = await client.call_tool("manage_recommendation", _recommend_request(read_book.pk, key="rec-2"))
        assert repeat.is_error
        assert "already recommended" in str(repeat.content)
        itself = await client.call_tool(
            "manage_recommendation", _recommend_request(read_book.pk, title=read_book.title, key="rec-3")
        )
        assert itself.is_error
        not_read = await client.call_tool("manage_recommendation", _recommend_request(unread.pk, key="rec-4"))
        assert not_read.is_error
        assert "hasn't read" in str(not_read.content) or "has read" in str(not_read.content)
    assert await BookRecommendation.objects.acount() == 1


async def test_remove_own_but_not_someone_elses(as_member, read_book, user, book_club, writes):
    """A member can remove their own recommendation but not another member's."""
    admins = await sync_to_async(BookRecommendation.objects.recommend)(
        book_club=book_club, source_book=read_book, user=user, book_data={"title": "Admin Pick", "author": "A"}
    )
    async with Client(as_member) as client:
        mine = await client.call_tool("manage_recommendation", _recommend_request(read_book.pk))
        theirs = await client.call_tool(
            "manage_recommendation",
            {"command": {"operation": "remove", "recommendation_id": str(admins.pk)}, "request_key": "rm-theirs"},
        )
        assert theirs.is_error
        removed = await client.call_tool(
            "manage_recommendation",
            {
                "command": {"operation": "remove", "recommendation_id": mine.structured_content["recommendation_id"]},
                "request_key": "rm-mine",
            },
        )
        assert not removed.is_error, removed.content
    assert [r.pk async for r in BookRecommendation.objects.all()] == [admins.pk]


async def test_admin_can_remove_any(as_user, read_book, other_user, other_membership, book_club, writes):
    """A club admin can remove a member's recommendation, and its Book row goes with it."""
    rec = await sync_to_async(BookRecommendation.objects.recommend)(
        book_club=book_club, source_book=read_book, user=other_user, book_data={"title": "Member Pick", "author": "M"}
    )
    async with Client(as_user) as client:
        result = await client.call_tool(
            "manage_recommendation",
            {"command": {"operation": "remove", "recommendation_id": str(rec.pk)}, "request_key": "rm"},
        )
        assert not result.is_error, result.content
    assert not await BookRecommendation.objects.aexists()
    assert not await Book.objects.filter(title="Member Pick").aexists()


async def test_other_clubs_stay_hidden(as_member, read_book, user, other_user, writes):
    """Another club's recommendations can't be read or removed."""
    other_club = await sync_to_async(BookClub.objects.create_with_admin)(name="Secret club", admin_user=user)
    await sync_to_async(other_club.set_current_book)(read_book, user)
    secret = await sync_to_async(BookRecommendation.objects.recommend)(
        book_club=other_club, source_book=read_book, user=user, book_data={"title": "Secret Pick", "author": "S"}
    )
    async with Client(as_member) as client:
        listed = await client.call_tool("inspect_recommendations")
        assert "Secret" not in str(listed.structured_content)
        removed = await client.call_tool(
            "manage_recommendation",
            {"command": {"operation": "remove", "recommendation_id": str(secret.pk)}, "request_key": "rm"},
        )
        assert removed.is_error
    assert await BookRecommendation.objects.filter(pk=secret.pk).aexists()


async def test_writes_need_switch_and_scope(read_book, other_user, other_membership, book_club, settings):
    """Writes respect the MCP write switch, and the read-only scope can't write."""
    settings.MCP_WRITES_ENABLED = False
    with auth_context_var.set(AuthenticatedUser(_token(other_user, book_club))):
        async with Client(create_server()) as client:
            result = await client.call_tool("manage_recommendation", _recommend_request(read_book.pk))
            assert result.is_error
            assert "disabled" in str(result.content)
    settings.MCP_WRITES_ENABLED = True
    with auth_context_var.set(AuthenticatedUser(_token(other_user, book_club, scopes=("club:read",)))):
        async with Client(create_server()) as client:
            assert not (await client.call_tool("inspect_recommendations")).is_error
            result = await client.call_tool("manage_recommendation", _recommend_request(read_book.pk))
            assert result.is_error
            assert "scope" in str(result.content).lower()
    assert not await BookRecommendation.objects.aexists()


@pytest.mark.filterwarnings("ignore")
async def test_command_fields_match_operation():
    """Each operation takes only its own fields."""
    with pytest.raises(ValidationError):
        RecommendationCommand.model_validate({"operation": "remove"})
    with pytest.raises(ValidationError):
        RecommendationCommand.model_validate(
            {"operation": "remove", "recommendation_id": "00000000-0000-0000-0000-000000000001", "title": "x"}
        )
    with pytest.raises(ValidationError):
        RecommendationCommand.model_validate({"operation": "recommend", "title": "x", "author": "y"})
