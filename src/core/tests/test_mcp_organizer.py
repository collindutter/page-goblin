"""Organizer ergonomics through official MCP clients and real transactional ORM mutations."""

from datetime import timedelta
from unittest.mock import Mock

import pytest
from asgiref.sync import sync_to_async
from django.db import connection
from django.utils import timezone
from mcp import Client

from core.mcp_server import create_server
from core.models import (
    Book,
    BookClubMembership,
    BookClubPoll,
    BookClubPollVote,
    ManagementAction,
    MeetingAvailability,
    MeetingProposal,
)
from core.notifications import NotificationType
from core.notifications.models import SentReminderRecord
from core.tests.mcp_helpers import token_for

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


@pytest.fixture(params=["auto", "legacy"])
def client_mode(request):
    """Exercise both official protocol paths."""
    return request.param


@pytest.fixture(autouse=True)
def external_delivery(settings, monkeypatch):
    """Replace only delivery services and enable writes, not production business rules."""
    settings.MCP_WRITES_ENABLED = True
    settings.TIME_ZONE = "UTC"
    notify = Mock()
    monkeypatch.setattr("core.models.notify_book_club", notify)
    monkeypatch.setattr("core.models.notify_user", Mock())
    monkeypatch.setattr("core.poll_management.notify_user", Mock())
    monkeypatch.setattr("core.meeting_management.notify_book_club", Mock())
    return notify


@pytest.fixture
def populated_request():
    """A valid future suggestion schedule opened early after population."""
    return {
        "command": {
            "operation": "create_and_open",
            "title": "Populated poll",
            "voting_type": "standard",
            "poll_opens_at": (timezone.now() + timedelta(days=1)).isoformat(),
            "poll_closes_at": (timezone.now() + timedelta(days=2)).isoformat(),
            "timezone": "UTC",
            "books": [{"title": "First", "author": "Author"}, {"title": "Second", "author": "Writer"}],
        },
        "request_key": "populated-create",
    }


async def test_create_and_open_replays_once(user, book_club, populated_request, client_mode, external_delivery):
    """Populate and open in one receipt; retries cannot duplicate books or sends."""
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **populated_request})
        assert not result.is_error
        retry = await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **populated_request})
        assert retry.structured_content == result.structured_content
        poll = await BookClubPoll.objects.aget(pk=result.structured_content["poll_id"])
        assert poll.status == "active"
        assert await poll.options.acount() == 2
        detail = await client.call_tool("inspect_polls", {"club_id": str(book_club.pk), "poll_id": str(poll.pk)})
        assert detail.structured_content["polls"][0]["status"] == "active"
    assert await Book.objects.acount() == 2
    assert await ManagementAction.objects.acount() == 1
    assert await SentReminderRecord.objects.filter(notification_type="poll_opened").acount() == 1
    external_delivery.assert_called_once()
    assert external_delivery.call_args.args[1] == NotificationType.POLL_OPEN_FOR_VOTING


async def test_population_failure_rolls_back_and_key_is_reusable(user, book_club, populated_request, client_mode):
    """An invalid nomination rejects the entire populated create and leaves its key reusable."""
    populated_request["command"]["books"][1]["url"] = "not-a-url"
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **populated_request})
        assert result.is_error
        assert await Book.objects.acount() == 0
        assert await BookClubPoll.objects.acount() == 0
        assert await SentReminderRecord.objects.acount() == 0
        assert await ManagementAction.objects.acount() == 0
        populated_request["command"]["books"] = populated_request["command"]["books"][:1]
        assert not (await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **populated_request})).is_error


def receipt_failure(*, install):
    """Induce a real database receipt insertion failure after domain mutation."""
    with connection.cursor() as cursor:
        if install:
            cursor.execute(
                "CREATE TRIGGER organizer_receipt_failure BEFORE INSERT ON core_managementaction "
                "BEGIN SELECT RAISE(ABORT, 'organizer receipt failure'); END"
            )
        else:
            cursor.execute("DROP TRIGGER organizer_receipt_failure")


async def test_create_and_open_receipt_failure_is_atomic(
    user, book_club, populated_request, client_mode, external_delivery
):
    """Database failure rolls back books, options, status, activity, reminders and sends."""
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        await sync_to_async(receipt_failure)(install=True)
        try:
            assert (await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **populated_request})).is_error
        finally:
            await sync_to_async(receipt_failure)(install=False)
        assert await Book.objects.acount() == 0
        assert await BookClubPoll.objects.acount() == 0
        assert await SentReminderRecord.objects.acount() == 0
        external_delivery.assert_not_called()
        assert not (await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **populated_request})).is_error


async def test_extension_preserves_votes_and_retries(user, book_club, poll, poll_option, client_mode):
    """Extending only resets closing-soon reminders; a replay does not reset a later reminder."""
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(status="active")
    vote = await sync_to_async(BookClubPollVote.objects.create_vote)(poll, user, {poll_option.pk: 1})
    for kind in ("poll_opened", "poll_closed", "poll_closing_soon"):
        await sync_to_async(SentReminderRecord.objects.record_sent)(poll, kind, user)
    later = poll.poll_closes_at + timedelta(days=1)
    request = {
        "command": {
            "operation": "extend_deadline",
            "poll_id": str(poll.pk),
            "poll_closes_at": later.isoformat(),
            "timezone": "UTC",
        },
        "request_key": "extend",
    }
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **request})
        assert not result.is_error
        assert not await SentReminderRecord.objects.filter(notification_type="poll_closing_soon").aexists()
        await sync_to_async(SentReminderRecord.objects.record_sent)(poll, "poll_closing_soon", user)
        assert (
            await client.call_tool("manage_poll", {"club_id": str(book_club.pk), **request})
        ).structured_content == result.structured_content
        assert await SentReminderRecord.objects.filter(notification_type="poll_closing_soon").aexists()
    await poll.arefresh_from_db()
    assert poll.poll_closes_at == later
    assert await BookClubPollVote.objects.filter(pk=vote.pk).aexists()
    assert await SentReminderRecord.objects.filter(notification_type__in=["poll_opened", "poll_closed"]).acount() == 2


@pytest.mark.parametrize("state", ["draft", "closed", "cancelled", "expired", "same", "earlier", "finalized"])
async def test_extension_never_revives_or_shortens(user, book_club, poll, poll_option, state, client_mode):
    """Only persisted active, unexpired, unfinalized polls accept a strictly longer deadline."""
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(status="active")
    later = poll.poll_closes_at + timedelta(days=1)
    if state in ("draft", "closed", "cancelled"):
        await BookClubPoll.objects.filter(pk=poll.pk).aupdate(status=state)
    if state == "expired":
        await BookClubPoll.objects.filter(pk=poll.pk).aupdate(poll_closes_at=timezone.now())
    if state == "same":
        later = poll.poll_closes_at
    if state == "earlier":
        later = poll.poll_closes_at - timedelta(hours=1)
    if state == "finalized":
        await book_club.current_book_history.acreate(book_id=poll_option.book_id, set_by_user=user, set_from_poll=poll)
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool(
            "manage_poll",
            {
                "club_id": str(book_club.pk),
                "command": {
                    "operation": "extend_deadline",
                    "poll_id": str(poll.pk),
                    "poll_closes_at": later.isoformat(),
                    "timezone": "UTC",
                },
                "request_key": "reject-extension",
            },
        )
        assert result.is_error
    assert not await ManagementAction.objects.aexists()


async def test_partial_meeting_edit_preserves_and_clears(user, book_club, meeting, client_mode):
    """Location-only edit needs no schedule resubmission; an explicit blank clears it."""
    original = meeting.meeting_at
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        for index, location in enumerate(("New room", "")):
            request = {
                "command": {"operation": "update_meeting", "meeting_id": str(meeting.pk), "meeting_location": location},
                "request_key": f"location-{index}",
            }
            result = await client.call_tool("manage_meeting", {"club_id": str(book_club.pk), **request})
            assert not result.is_error
            assert (
                await client.call_tool("manage_meeting", {"club_id": str(book_club.pk), **request})
            ).structured_content == result.structured_content
            await meeting.arefresh_from_db()
            assert meeting.meeting_location == location
            assert meeting.meeting_at == original
            assert meeting.book_id is not None
            assert meeting.timezone == "UTC"
        assert not (
            await client.call_tool(
                "manage_meeting",
                {
                    "club_id": str(book_club.pk),
                    "command": {
                        "operation": "update_meeting",
                        "meeting_id": str(meeting.pk),
                        "meeting_at": "2040-06-10T15:00:00-04:00",
                        "timezone": "America/New_York",
                    },
                    "request_key": "reschedule",
                },
            )
        ).is_error
    await meeting.arefresh_from_db()
    assert meeting.meeting_at.isoformat() == "2040-06-10T19:00:00+00:00"
    assert meeting.timezone == "America/New_York"
    assert meeting.meeting_location == ""


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"timezone": "UTC"},
        {"meeting_location": None},
        {"meeting_at": "2040-06-10T19:00:00+00:00"},
        {"meeting_at": "2040-06-10T19:00:00+00:00", "timezone": "America/New_York"},
        {"meeting_at": "2040-03-11T02:30:00-05:00", "timezone": "America/New_York"},
    ],
)
async def test_partial_edit_rejects_missing_or_inconsistent_zone(user, book_club, meeting, fields, client_mode):
    """Changed instants need a matching local IANA offset, including nonexistent DST hours."""
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool(
            "manage_meeting",
            {
                "club_id": str(book_club.pk),
                "command": {"operation": "update_meeting", "meeting_id": str(meeting.pk), **fields},
                "request_key": "invalid-partial",
            },
        )
        assert result.is_error
    assert not await ManagementAction.objects.aexists()


async def test_organizer_role_and_active_membership_required(
    user, other_user, book_club, other_membership, poll, poll_option, meeting, client_mode
):
    """A superuser ordinary member still cannot perform organizer operations."""
    other_user.is_superuser = True
    await other_user.asave(update_fields=["is_superuser"])
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(status="active")
    async with Client(create_server(lambda: token_for(other_user.pk, book_club.pk)), mode=client_mode) as client:
        for name, command in (
            (
                "manage_poll",
                {
                    "operation": "extend_deadline",
                    "poll_id": str(poll.pk),
                    "timezone": "UTC",
                    "poll_closes_at": (poll.poll_closes_at + timedelta(days=1)).isoformat(),
                },
            ),
            (
                "manage_meeting",
                {"operation": "update_meeting", "meeting_id": str(meeting.pk), "meeting_location": "Spoofed"},
            ),
        ):
            assert (
                await client.call_tool(name, {"club_id": str(book_club.pk), "command": command, "request_key": name})
            ).is_error
        await BookClubMembership.objects.filter(pk=other_membership.pk).adelete()
        assert (await client.call_tool("inspect_polls", {"club_id": str(book_club.pk)})).is_error
    assert not await ManagementAction.objects.aexists()


async def test_effective_inspection_is_select_only(user, book_club, poll, poll_option, meeting_proposal, client_mode):
    """Read adapters expose effective expiry while leaving persisted state and receipts untouched."""
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(
        status="draft",
        poll_opens_at=timezone.now() - timedelta(days=2),
        poll_closes_at=timezone.now() - timedelta(days=1),
    )
    await MeetingProposal.objects.filter(pk=meeting_proposal.pk).aupdate(status="draft", closes_at=timezone.now())
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        result = await client.call_tool("inspect_polls", {"club_id": str(book_club.pk), "poll_id": str(poll.pk)})
        assert result.structured_content["polls"][0]["status"] == "closed"
        assert result.structured_content["polls"][0]["persisted_status"] == "draft"
        proposal = await client.call_tool(
            "inspect_meetings", {"club_id": str(book_club.pk), "proposal_id": str(meeting_proposal.pk)}
        )
        assert proposal.structured_content["status"] == "closed"
        assert proposal.structured_content["persisted_status"] == "draft"
        assert proposal.structured_content["accepting_availability"] is False
        context = await client.call_tool("get_club_context", {"club_id": str(book_club.pk)})
        assert context.structured_content["polls"][0]["status"] == "closed"
        assert context.structured_content["proposals"][0]["status"] == "closed"
    await poll.arefresh_from_db()
    await meeting_proposal.arefresh_from_db()
    assert poll.status == meeting_proposal.status == "draft"
    assert not await SentReminderRecord.objects.aexists()
    assert not await MeetingAvailability.objects.aexists()


async def test_expired_vote_and_availability_rejected(
    user, book_club, poll, poll_option, meeting_proposal, client_mode
):
    """Expired persisted active/open states are not usable while the scheduler is behind."""
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(status="active", poll_closes_at=timezone.now())
    await MeetingProposal.objects.filter(pk=meeting_proposal.pk).aupdate(closes_at=timezone.now())
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        for name, command in (
            ("manage_poll", {"operation": "vote", "poll_id": str(poll.pk), "ballot": [str(poll_option.pk)]}),
            (
                "manage_meeting",
                {
                    "operation": "set_availability",
                    "proposal_id": str(meeting_proposal.pk),
                    "slots": ["2040-06-10T19:00:00+00:00"],
                    "availability_level": 1,
                },
            ),
        ):
            assert (
                await client.call_tool(name, {"club_id": str(book_club.pk), "command": command, "request_key": name})
            ).is_error
    assert not await BookClubPollVote.objects.aexists()
    assert not await MeetingAvailability.objects.aexists()
    assert not await ManagementAction.objects.aexists()


@pytest.mark.parametrize("resource", ["extension", "meeting"])
async def test_existing_mutation_receipt_rollback(user, book_club, poll, poll_option, meeting, resource, client_mode):
    """Receipt failure restores deadline/reminder deletion or the isolated meeting field edit."""
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(status="active")
    await sync_to_async(SentReminderRecord.objects.record_sent)(poll, "poll_closing_soon", user)
    command = (
        {
            "operation": "extend_deadline",
            "poll_id": str(poll.pk),
            "timezone": "UTC",
            "poll_closes_at": (poll.poll_closes_at + timedelta(days=1)).isoformat(),
        }
        if resource == "extension"
        else {"operation": "update_meeting", "meeting_id": str(meeting.pk), "meeting_location": "Replacement"}
    )
    name = "manage_poll" if resource == "extension" else "manage_meeting"
    request = {"command": command, "request_key": "existing-rollback"}
    original_deadline, original_location = poll.poll_closes_at, meeting.meeting_location
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        await sync_to_async(receipt_failure)(install=True)
        try:
            assert (await client.call_tool(name, {"club_id": str(book_club.pk), **request})).is_error
        finally:
            await sync_to_async(receipt_failure)(install=False)
        await poll.arefresh_from_db()
        await meeting.arefresh_from_db()
        assert poll.poll_closes_at == original_deadline
        assert meeting.meeting_location == original_location
        assert await SentReminderRecord.objects.filter(notification_type="poll_closing_soon").aexists()
        assert not await ManagementAction.objects.aexists()
        assert not (await client.call_tool(name, {"club_id": str(book_club.pk), **request})).is_error


async def test_individual_book_edit_validates_club_choice(
    user, book_club, meeting, poll_option, second_book, client_mode
):
    """A replacement book must belong to this club; no unrelated location/instant/zone is sent."""
    original = (meeting.meeting_at, meeting.meeting_location, meeting.timezone)
    request = {
        "command": {"operation": "update_meeting", "meeting_id": str(meeting.pk), "book_id": str(second_book.pk)},
        "request_key": "book-only",
    }
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        assert (await client.call_tool("manage_meeting", {"club_id": str(book_club.pk), **request})).is_error
        request["command"]["book_id"] = str(poll_option.book_id)
        assert not (await client.call_tool("manage_meeting", {"club_id": str(book_club.pk), **request})).is_error
    await meeting.arefresh_from_db()
    assert meeting.book_id == poll_option.book_id
    assert (meeting.meeting_at, meeting.meeting_location, meeting.timezone) == original


@pytest.mark.parametrize(
    "fields",
    [
        {"poll_closes_at": "2040-06-10T19:00:00+00:00"},
        {"poll_closes_at": "2040-06-10T19:00:00+00:00", "timezone": "Invalid/Zone"},
        {"poll_closes_at": "2040-06-10T19:00:00+00:00", "timezone": "America/New_York"},
        {"poll_closes_at": "2040-03-11T02:30:00-05:00", "timezone": "America/New_York"},
        {"poll_closes_at": "2040-06-10T19:00:00", "timezone": "UTC"},
    ],
)
async def test_extension_requires_explicit_matching_zone(user, book_club, poll, poll_option, fields, client_mode):
    """Schema enforces aware instants and an IANA zone matching local time, offset and DST."""
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(status="active")
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        assert (
            await client.call_tool(
                "manage_poll",
                {
                    "club_id": str(book_club.pk),
                    "command": {"operation": "extend_deadline", "poll_id": str(poll.pk), **fields},
                    "request_key": "invalid-extension-zone",
                },
            )
        ).is_error
    assert not await ManagementAction.objects.aexists()


@pytest.mark.parametrize("resource", ["extension", "meeting"])
async def test_near_time_change_receipt_failure_never_notifies(
    user, book_club, poll, poll_option, meeting, resource, client_mode, monkeypatch
):
    """The existing time-change signal cannot leak sends before a management receipt commits."""
    notify = Mock()
    monkeypatch.setattr("core.models.notify_user", notify)
    monkeypatch.setattr("core.signals.notify_user", notify)
    await BookClubPoll.objects.filter(pk=poll.pk).aupdate(
        status="active", poll_closes_at=timezone.now() + timedelta(minutes=10)
    )
    command = (
        {
            "operation": "extend_deadline",
            "poll_id": str(poll.pk),
            "timezone": "UTC",
            "poll_closes_at": (timezone.now() + timedelta(minutes=30)).isoformat(),
        }
        if resource == "extension"
        else {
            "operation": "update_meeting",
            "meeting_id": str(meeting.pk),
            "timezone": "UTC",
            "meeting_at": (timezone.now() + timedelta(minutes=30)).isoformat(),
        }
    )
    name = "manage_poll" if resource == "extension" else "manage_meeting"
    request = {"command": command, "request_key": "near-time-change"}
    async with Client(create_server(lambda: token_for(user.pk, book_club.pk)), mode=client_mode) as client:
        await sync_to_async(receipt_failure)(install=True)
        try:
            assert (await client.call_tool(name, {"club_id": str(book_club.pk), **request})).is_error
        finally:
            await sync_to_async(receipt_failure)(install=False)
        notify.assert_not_called()
        assert not await SentReminderRecord.objects.aexists()
        result = await client.call_tool(name, {"club_id": str(book_club.pk), **request})
        assert not result.is_error
        notify.assert_called_once()
        assert (
            await client.call_tool(name, {"club_id": str(book_club.pk), **request})
        ).structured_content == result.structured_content
        notify.assert_called_once()
