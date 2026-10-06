"""Reading and catalog tools through actual MCP calls, real ORM and atomic receipts."""

from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.db import connection
from django.utils import timezone
from mcp import Client

from core.mcp_server import create_server
from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubMembership,
    BookClubRating,
    ManagementAction,
    Meeting,
)
from core.reading_commands import ReadingCommand, TitleSearch
from core.tests.mcp_helpers import token_for

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


@pytest.fixture(params=["auto", "legacy"])
def client_mode(request):
    """Exercise both official MCP protocol paths."""
    return request.param


@pytest.fixture
def reading(user, book_club, book, settings):
    """Prepare isolated current reading and enable the existing write switch."""
    settings.MCP_WRITES_ENABLED = True
    BookClub.objects.filter(pk=book_club.pk).update(current_book=book)
    return {"operation": "rate", "book_id": str(book.pk), "rating": 4.2}


async def test_reading_discovery_uses_shared_schemas(user, book_club, client_mode):
    """Commands do not accept another actor; external catalog reads are marked open-world."""
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    for name, command in (("manage_reading", ReadingCommand), ("search_titles", TitleSearch)):
        schema = tools[name].input_schema
        assert schema["$defs"][command.__name__]["properties"] == command.model_json_schema()["properties"]
        assert schema["$defs"][command.__name__]["additionalProperties"] is False
    assert tools["search_titles"].annotations is not None
    assert tools["inspect_reading_history"].annotations is not None
    assert tools["search_titles"].annotations.open_world_hint is True
    assert tools["search_titles"].annotations.read_only_hint is True
    assert tools["inspect_reading_history"].annotations.open_world_hint is False
    assert set(tools["manage_reading"].input_schema["properties"]) == {"club_id", "command", "request_key"}


async def test_own_rating_progress_retry_and_conflict(user, book_club, book, other_user, reading, client_mode):
    """Ordinary members can write themselves, preserve the other status field, and retry exactly once."""
    await sync_to_async(book_club.add_member)(user=other_user, added_by_user=user)
    arguments = {"command": reading, "request_key": "rating"}
    async with Client(create_server(lambda: token_for(other_user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})
        assert not result.is_error, result.content
        assert result.structured_content["own_status"]["rating"] == 4.2
        progress = {
            "command": {"operation": "progress", "book_id": str(book.pk), "progress": 73},
            "request_key": "progress",
        }
        changed = await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **progress})
        assert not changed.is_error, changed.content
        assert changed.structured_content["own_status"] == {"rating": 4.2, "rating_scale": "five_star", "progress": 73}
        assert (
            await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})
        ).structured_content == result.structured_content
        assert (
            await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **progress})
        ).structured_content == changed.structured_content
        conflict = {**arguments, "command": {**reading, "rating": 2.5}}
        assert (await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **conflict})).is_error
        # Adding a caller-supplied identity must fail before touching another member.
        spoof = {"command": {**reading, "user_id": user.pk}, "request_key": "spoof"}
        assert (await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **spoof})).is_error
    assert await BookClubRating.objects.acount() == 1
    rating = await BookClubRating.objects.aget()
    assert rating.rated_by_user_id == other_user.pk
    assert rating.reading_progress == 73
    assert rating.rating == 4.2
    assert await ManagementAction.objects.acount() == 2
    receipt = await ManagementAction.objects.aget(request_key="rating")
    assert receipt.kind == "reading"
    assert receipt.completed_at is not None
    assert receipt.result == result.structured_content


@pytest.mark.parametrize(
    "invalid",
    [{"rating": 5.1}, {"rating": 4.25}, {"progress": -1}, {"progress": 101}, {"progress": 1.5}, {"progress": True}],
)
async def test_invalid_values_do_not_reserve_request_key(user, book_club, reading, invalid, client_mode):
    """Real form/Pydantic failures leave neither own records nor receipts, so correction can reuse a key."""
    field = next(iter(invalid))
    command = {"operation": "rate" if field == "rating" else "progress", "book_id": reading["book_id"], **invalid}
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        assert (
            await client.call_tool(
                "manage_reading", {"club_id": str(book_club.pk), "command": command, "request_key": "fix"}
            )
        ).is_error
        assert await ManagementAction.objects.acount() == 0
        assert await BookClubRating.objects.acount() == 0
        corrected = await client.call_tool(
            "manage_reading", {"club_id": str(book_club.pk), "command": reading, "request_key": "fix"}
        )
        assert not corrected.is_error, corrected.content


async def test_configured_ten_point_scale_and_progress_first(user, book_club, book, reading, client_mode):
    """Progress-only rows never force the default stored scale onto a later configured-scale rating."""
    await BookClubConfiguration.objects.filter(book_club=book_club).aupdate(rating_scale_type="ten_point")
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        assert not (
            await client.call_tool(
                "manage_reading",
                {
                    "club_id": str(book_club.pk),
                    "command": {"operation": "progress", "book_id": str(book.pk), "progress": 0},
                    "request_key": "start",
                },
            )
        ).is_error
        rated = await client.call_tool(
            "manage_reading",
            {"club_id": str(book_club.pk), "command": {**reading, "rating": 9.7}, "request_key": "rate"},
        )
        assert not rated.is_error, rated.content
        assert rated.structured_content["own_status"] == {"rating": 9.7, "rating_scale": "ten_point", "progress": 0}


async def test_history_and_writes_are_club_scoped(user, book_club, book, other_user, second_book, reading, client_mode):
    """A foreign book ID neither resolves title/history nor qualifies for own rating/progress writes."""
    foreign = await sync_to_async(BookClub.objects.create_with_admin)(name="Secret", admin_user=other_user)
    await BookClub.objects.filter(pk=foreign.pk).aupdate(current_book=second_book)
    await BookClubCurrentBookHistory.objects.acreate(book_club=foreign, book=second_book, set_by_user=other_user)
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("inspect_reading_history", {"club_id": str(book_club.pk)})
        assert not result.is_error, result.content
        assert [entry["book_id"] for entry in result.structured_content["books"]] == [str(book.pk)]
        assert "Second Test Book" not in str(result.structured_content)
        assert (
            await client.call_tool(
                "inspect_reading_history", {"club_id": str(book_club.pk), "book_id": str(second_book.pk)}
            )
        ).is_error
        for command in (
            {**reading, "book_id": str(second_book.pk)},
            {"operation": "progress", "book_id": str(second_book.pk), "progress": 20},
        ):
            assert (
                await client.call_tool(
                    "manage_reading", {"club_id": str(book_club.pk), "command": command, "request_key": "foreign"}
                )
            ).is_error
    assert await ManagementAction.objects.acount() == 0
    assert await BookClubRating.objects.acount() == 0


async def test_mcp_history_hides_other_ratings_and_does_not_close_entries(
    user, book_club, book, other_user, second_book, meeting, reading, client_mode
):
    """Hidden numeric values/counts/averages are omitted, including with a progress-only own record."""
    await BookClubConfiguration.objects.filter(book_club=book_club).aupdate(show_ratings_before_closed=True)
    await BookClubRating.objects.acreate(book_club=book_club, book=book, rated_by_user=other_user, rating=1.5)
    stale = await BookClubCurrentBookHistory.objects.acreate(book_club=book_club, book=second_book, set_by_user=user)
    await Meeting.objects.acreate(
        book_club=book_club,
        book=second_book,
        in_charge_user=user,
        meeting_at=timezone.now() - timedelta(days=7),
        meeting_location="Past room",
    )
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        for progress_only in (False, True):
            if progress_only:
                await BookClubRating.objects.acreate(
                    book_club=book_club, book=book, rated_by_user=user, reading_progress=80
                )
            result = await client.call_tool(
                "inspect_reading_history", {"club_id": str(book_club.pk), "book_id": str(book.pk)}
            )
            assert not result.is_error, result.content
            entry = result.structured_content["books"][0]
            assert entry["ratings_visible"] is False
            assert not {"ratings", "average_rating", "rating_count"} & entry.keys()
        assert not (
            await client.call_tool(
                "manage_reading", {"club_id": str(book_club.pk), "command": reading, "request_key": "unlock"}
            )
        ).is_error
        visible = await client.call_tool(
            "inspect_reading_history", {"club_id": str(book_club.pk), "book_id": str(book.pk)}
        )
        assert visible.structured_content["books"][0]["rating_count"] == 2
        assert visible.structured_content["books"][0]["average_rating"] == pytest.approx(2.85)
        assert not (await client.call_tool("inspect_reading_history", {"club_id": str(book_club.pk)})).is_error
    await stale.arefresh_from_db()
    assert stale.closed_at is None


@pytest.mark.parametrize("denial", ["inactive", "demo", "removed", "superuser"])
async def test_membership_rechecked_before_replay_and_reads(user, book_club, reading, denial, client_mode):
    """Connected clients, even superusers, cannot replay receipts or read after identity revocation."""
    arguments = {"command": reading, "request_key": "replay"}
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        assert not (await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})).is_error
        if denial == "inactive":
            await type(user).objects.filter(pk=user.pk).aupdate(is_active=False)
        elif denial == "demo":
            await type(user).objects.filter(pk=user.pk).aupdate(is_demo=True)
        else:
            await BookClubMembership.objects.filter(user=user, book_club=book_club).adelete()
            if denial == "superuser":
                await type(user).objects.filter(pk=user.pk).aupdate(is_superuser=True)
        assert (await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})).is_error
        assert (await client.call_tool("inspect_reading_history", {"club_id": str(book_club.pk)})).is_error
        assert (
            await client.call_tool("search_titles", {"club_id": str(book_club.pk), "command": {"query": "Dune"}})
        ).is_error
    assert await ManagementAction.objects.acount() == 1


async def test_disabled_reading_writes(user, book_club, reading, settings, client_mode):
    """The shared operational kill switch applies to this seam too."""
    settings.MCP_WRITES_ENABLED = False
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool(
            "manage_reading", {"club_id": str(book_club.pk), "command": reading, "request_key": "disabled"}
        )
        assert result.is_error
        assert "disabled" in str(result.content)
        assert not (await client.call_tool("inspect_reading_history", {"club_id": str(book_club.pk)})).is_error
    assert await ManagementAction.objects.acount() == 0


def receipt_trigger(*, install):
    """Use a real SQLite failure after the mutation rather than mocking domain or receipt code."""
    with connection.cursor() as cursor:
        if install:
            cursor.execute("""
                CREATE TRIGGER reading_receipt_failure BEFORE INSERT ON core_managementaction
                WHEN NEW.kind = 'reading'
                BEGIN SELECT RAISE(ABORT, 'receipt failure'); END
            """)
        else:
            cursor.execute("DROP TRIGGER reading_receipt_failure")


async def test_receipt_failure_rolls_back_and_key_can_retry(user, book_club, reading, client_mode):
    """Failure committing the receipt rolls back the actual rating insert and its activity too."""
    arguments = {"command": reading, "request_key": "rollback"}
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        await sync_to_async(receipt_trigger)(install=True)
        try:
            assert (await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})).is_error
            assert await BookClubRating.objects.acount() == 0
            assert await ManagementAction.objects.acount() == 0
        finally:
            await sync_to_async(receipt_trigger)(install=False)
        assert not (await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})).is_error
    assert await BookClubRating.objects.acount() == 1
    assert await ManagementAction.objects.acount() == 1


async def test_history_pagination_through_call_tool(user, book_club, book, reading, client_mode):
    """The MCP path preserves bounded unique pages and validates offsets."""
    for index in range(21):
        historical = await Book.objects.acreate(title=f"Past {index}", author="Author")
        await BookClubCurrentBookHistory.objects.acreate(
            book_club=book_club, book=historical, set_by_user=user, closed_at=timezone.now() - timedelta(days=2)
        )
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        first = (await client.call_tool("inspect_reading_history", {"club_id": str(book_club.pk)})).structured_content
        second = (
            await client.call_tool(
                "inspect_reading_history", {"club_id": str(book_club.pk), "offset": first["next_offset"]}
            )
        ).structured_content
        assert first["books"][0]["book_id"] == str(book.pk)
        assert len(first["books"]) == 20
        assert len(second["books"]) == 2
        assert len({entry["book_id"] for entry in first["books"] + second["books"]}) == 22
        assert second["next_offset"] is None
        assert (
            await client.call_tool("inspect_reading_history", {"club_id": str(book_club.pk), "offset": -1})
        ).is_error


async def test_catalog_search_pagination_provenance_and_no_writes(user, book_club, client_mode):
    """Only HTTP is mocked: actual catalog parsing/cache, MCP and ORM establish read-only behavior."""
    await cache.aclear()
    requests = []

    async def external_get(_self, url, *, params, headers) -> httpx.Response:
        requests.append(params)
        offset = params["offset"]
        docs = [
            {
                "key": f"/works/OL{offset + index}W",
                "title": f"Dune {offset + index}",
                "author_name": ["Frank Herbert"],
                "first_publish_year": 1965,
                "cover_i": 42,
                "number_of_pages_median": 400,
            }
            for index in range(2 if offset == 0 else 1)
        ]
        return httpx.Response(200, json={"docs": docs, "numFound": 3}, request=httpx.Request("GET", url))

    with patch("httpx.AsyncClient.get", new=external_get):
        async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
            first = await client.call_tool(
                "search_titles", {"club_id": str(book_club.pk), "command": {"query": " Dune ", "limit": 2}}
            )
            assert not first.is_error, first.content
            page = first.structured_content
            assert page["source"] == "Open Library"
            assert page["total"] == 3
            assert page["next_offset"] == 2
            assert page["results"][0]["open_library_key"] == "/works/OL0W"
            assert page["results"][0]["url"] == "https://openlibrary.org/works/OL0W"
            assert page["results"][0]["author"] == "Frank Herbert"
            assert page["results"][0]["page_count"] == 400
            second = await client.call_tool(
                "search_titles",
                {"club_id": str(book_club.pk), "command": {"query": "Dune", "limit": 2, "offset": 2}},
            )
            assert second.structured_content["next_offset"] is None
            assert len(second.structured_content["results"]) == 1
            assert (
                await client.call_tool(
                    "search_titles", {"club_id": str(book_club.pk), "command": {"query": "Dune", "limit": 2}}
                )
            ).structured_content == page
    assert len(requests) == 2
    assert requests[0]["title"] == "Dune"
    assert requests[1]["offset"] == 2
    assert await Book.objects.acount() == 0
    assert await BookClubRating.objects.acount() == 0
    assert await ManagementAction.objects.acount() == 0


@pytest.mark.parametrize("failure", ["timeout", "network", "status", "json", "shape"])
async def test_catalog_external_failures_are_not_empty_success(user, book_club, failure, client_mode):
    """Timeouts, outages and malformed data have explicit retriable errors, never fabricated no matches."""
    await cache.aclear()

    async def external_get(_self, url, *, params, headers) -> httpx.Response:
        if failure == "timeout":
            msg = "timeout"
            raise httpx.TimeoutException(msg)
        if failure == "network":
            msg = "offline"
            raise httpx.ConnectError(msg)
        request = httpx.Request("GET", url)
        if failure == "status":
            return httpx.Response(503, request=request)
        if failure == "json":
            return httpx.Response(200, text="not json", request=request)
        return httpx.Response(200, json={"docs": "not a list", "numFound": 3}, request=request)

    with patch("httpx.AsyncClient.get", new=external_get):
        async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
            result = await client.call_tool(
                "search_titles", {"club_id": str(book_club.pk), "command": {"query": "Dune"}}
            )
            assert result.is_error
            assert "Open Library" in str(result.content)
            assert "Retry later" in str(result.content)
    assert await Book.objects.acount() == 0
    assert await ManagementAction.objects.acount() == 0


@pytest.mark.parametrize(
    "command",
    [
        {"query": "a"},
        {"query": "x" * 201},
        {"query": "Dune", "offset": -1},
        {"query": "Dune", "offset": 10001},
        {"query": "Dune", "limit": 21},
        {"query": "Dune", "limit": 0},
    ],
)
async def test_catalog_query_bounds(user, book_club, command, client_mode):
    """Invalid bounds fail schema validation before any external access."""
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        assert (await client.call_tool("search_titles", {"club_id": str(book_club.pk), "command": command})).is_error


@pytest.mark.parametrize("closed", [False, True])
async def test_mcp_closed_or_past_meeting_visibility(user, book_club, book, other_user, closed, client_mode):
    """With early visibility disabled, closure or an elapsed meeting reveals club-only historical ratings."""
    if closed:
        await BookClubCurrentBookHistory.objects.acreate(
            book_club=book_club, book=book, set_by_user=user, closed_at=timezone.now() - timedelta(days=2)
        )
    else:
        await BookClub.objects.filter(pk=book_club.pk).aupdate(current_book=book)
        await Meeting.objects.acreate(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=timezone.now() - timedelta(days=2),
            meeting_location="Room",
        )
    await BookClubRating.objects.acreate(book_club=book_club, book=book, rated_by_user=other_user, rating=3.6)
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool(
            "inspect_reading_history", {"club_id": str(book_club.pk), "book_id": str(book.pk)}
        )
        assert not result.is_error, result.content
        record = result.structured_content["books"][0]
        assert record["ratings_visible"] is True
        assert record["own_status"] is None
        assert record["rating_count"] == 1
        assert record["average_rating"] == pytest.approx(3.6)
        assert record["ratings"] == [{"member_id": other_user.pk, "rating": 3.6, "rating_scale": "five_star"}]
    assert await ManagementAction.objects.acount() == 0


async def test_progress_and_rating_retries_after_current_book_changes(
    user, book_club, book, second_book, reading, client_mode
):
    """Committed results remain replayable even when the book stops being eligible; new changes revalidate."""
    arguments = {"command": {"operation": "progress", "book_id": str(book.pk), "progress": 100}, "request_key": "done"}
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})
        assert not result.is_error, result.content
        await BookClub.objects.filter(pk=book_club.pk).aupdate(current_book=second_book)
        assert (
            await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments})
        ).structured_content == result.structured_content
        assert (
            await client.call_tool("manage_reading", {"club_id": str(book_club.pk), **arguments, "request_key": "new"})
        ).is_error
    assert await ManagementAction.objects.acount() == 1
    rating = await BookClubRating.objects.aget()
    assert rating.reading_progress == 100
    assert rating.rating is None


async def test_catalog_failure_recovery_and_empty_matches(user, book_club, client_mode):
    """A failed external query is not cached as an empty result; real empty matches are successful reads."""
    await cache.aclear()
    calls = []

    async def external_get(_self, url, *, params, headers) -> httpx.Response:
        calls.append(params)
        if len(calls) == 1:
            msg = "offline"
            raise httpx.ConnectError(msg)
        return httpx.Response(200, json={"numFound": 0, "docs": []}, request=httpx.Request("GET", url))

    with patch("httpx.AsyncClient.get", new=external_get):
        async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
            arguments = {"command": {"query": "Missing title"}}
            assert (await client.call_tool("search_titles", {"club_id": str(book_club.pk), **arguments})).is_error
            recovered = await client.call_tool("search_titles", {"club_id": str(book_club.pk), **arguments})
            assert not recovered.is_error, recovered.content
            assert recovered.structured_content["results"] == []
            assert recovered.structured_content["total"] == 0
            assert recovered.structured_content["next_offset"] is None
    assert len(calls) == 2
    assert await Book.objects.acount() == 0


async def test_mcp_reading_selects_latest_same_book_period(
    user, book_club, book, repeated_reading_history, client_mode
):
    """Both real MCP modes preserve latest-period timestamps and deterministic UUID tie-breaking."""
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("inspect_reading_history", {"club_id": str(book_club.pk)})
    assert not result.is_error, result.content
    assert len(result.structured_content["books"]) == 1
    entry = result.structured_content["books"][0]
    assert entry["book_id"] == str(book.pk)
    assert entry["history_entry_id"] == str(repeated_reading_history.pk)
    assert entry["set_at"] == repeated_reading_history.set_at.isoformat()
    assert entry["closed_at"] == repeated_reading_history.closed_at.isoformat()
