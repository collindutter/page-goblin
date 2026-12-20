"""Real ORM lifecycle tests for the actor_scope-scoped meeting domain seam."""

import json
from datetime import UTC, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from guardian.shortcuts import remove_perm
from pydantic import ValidationError as CommandValidationError

from core.meeting_commands import MeetingCommand
from core.models import BookClub, BookClubMembership, Meeting, MeetingAvailability, MeetingProposal, MeetingRSVP

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def pilot_settings(settings):
    """Use only the synthetic verified identity; no transport is enabled."""
    settings.TIME_ZONE = "UTC"


@pytest.fixture
def actor_scope(user, book_club):
    """A verified pilot actor_scope."""
    return SimpleNamespace(user=user, book_club=book_club)


@pytest.fixture(autouse=True)
def notifications(monkeypatch):
    """Replace only external notification delivery, not domain code."""
    notify = Mock()
    monkeypatch.setattr("core.meeting_management.notify_book_club", notify)
    monkeypatch.setattr("core.models.notify_user", Mock())
    return notify


@pytest.fixture
def request_data(book, poll_option):
    """The poll association makes the book selectable in this club."""
    return {
        "operation": "create_meeting",
        "book_id": book.pk,
        "meeting_at": "2040-06-10T19:00:00+00:00",
        "timezone": "UTC",
        "meeting_location": "Library",
    }


@pytest.fixture
def proposal_data():
    """A fixed future schedule with eight 15-minute slots."""
    return {
        "operation": "create_proposal",
        "title": "June discussion",
        "description": "Discuss the ending",
        "selected_dates": ["2040-06-10"],
        "time_start": "19:00",
        "time_end": "21:00",
        "closes_at": "2040-06-09T19:00:00+00:00",
        "timezone": "UTC",
    }


@pytest.fixture
def proposal(actor_scope, proposal_data):
    """Create through the real agent function."""
    result = Meeting.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, MeetingCommand(**proposal_data)
    )
    return MeetingProposal.objects.get(pk=result["proposal_id"])


def test_direct_meeting_lifecycle(actor_scope, request_data, notifications, django_capture_on_commit_callbacks):
    """Preview stays read-only; create/edit/delete persist and notify only at commit."""
    command = MeetingCommand(**request_data)
    first = Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert first == Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert len(first["version"]) == 64
    assert len(first["summary"]) < 1400
    assert "Library" in first["summary"] and str(request_data["book_id"]) in first["summary"]
    assert Meeting.objects.count() == 0
    notifications.assert_not_called()
    with django_capture_on_commit_callbacks(execute=True):
        result = Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
        notifications.assert_not_called()
    notifications.assert_called_once()
    meeting = Meeting.objects.get(pk=result["meeting_id"])
    assert meeting.book_id == request_data["book_id"]
    assert meeting.in_charge_user_id == actor_scope.user.pk
    assert meeting.timezone == "UTC"
    edit = MeetingCommand(
        **{
            **request_data,
            "operation": "update_meeting",
            "meeting_id": meeting.pk,
            "meeting_at": "2040-06-10T15:00:00-04:00",
            "timezone": "America/New_York",
            "meeting_location": "Cafe",
        }
    )
    Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, edit)
    meeting.refresh_from_db()
    assert meeting.meeting_at == datetime(2040, 6, 10, 19, tzinfo=UTC)
    assert meeting.timezone == "America/New_York"
    assert meeting.meeting_location == "Cafe"
    delete = MeetingCommand(operation="delete_meeting", meeting_id=meeting.pk)
    assert (
        "America/New_York"
        in Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, delete)["summary"]
    )
    with django_capture_on_commit_callbacks(execute=True):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, delete)
    assert not Meeting.objects.exists()
    assert notifications.call_args.args[2]["meeting_timezone"] == "America/New_York"
    with pytest.raises(ValidationError, match="not found"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, delete)


def test_direct_execution_has_no_confirmation_size_limit(actor_scope, request_data):
    """Valid meeting updates do not depend on a dialog's text budget."""
    data = {**request_data, "meeting_location": "X" * 500}
    created = Meeting.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        MeetingCommand.model_validate(data),
    )
    meeting = Meeting.objects.select_related("book").get(pk=created["meeting_id"])
    meeting.book.title = "T" * 300
    meeting.book.save(update_fields=["title"])
    command = MeetingCommand.model_validate(
        {
            **data,
            "operation": "update_meeting",
            "meeting_id": str(meeting.pk),
            "meeting_location": "Y" * 500,
        }
    )
    result = Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    meeting.refresh_from_db()
    assert meeting.meeting_location == "Y" * 500
    assert len(result["summary"]) > 1400


def test_calendar_exports_and_scoped_lists(actor_scope, request_data):
    """Calendar links and authenticated ICS URL use production model/URL helpers."""
    result = Meeting.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, MeetingCommand(**request_data)
    )
    detail = Meeting.objects.inspect_for_agent(
        actor_scope.book_club, actor_scope.user, meeting_id=UUID(result["meeting_id"])
    )
    assert detail["book_id"] == str(request_data["book_id"])
    assert "google" in detail["calendar_links"]
    assert "outlook" in detail["calendar_links"]
    assert result["meeting_id"] in detail["ics_url"]
    assert "BEGIN:VCALENDAR" in Meeting.objects.get(pk=result["meeting_id"]).generate_ics()
    listing = Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)
    assert listing["meetings"][0]["meeting_id"] == result["meeting_id"]
    assert listing["books"][0]["book_id"] == str(request_data["book_id"])
    json.dumps(detail)
    json.dumps(listing)


def test_proposal_availability_finalize_delete_lifecycle(actor_scope, proposal, request_data, other_membership):
    """Own availability is isolated, best counts are real, and finalization is once-only."""
    other = MeetingAvailability.objects.create(
        proposal=proposal,
        user=other_membership.user,
        datetime=datetime(2040, 6, 10, 19, tzinfo=UTC),
        availability_level=0,
    )
    command = MeetingCommand.model_validate(
        {
            "operation": "set_availability",
            "proposal_id": proposal.pk,
            "slots": ["2040-06-10T19:00:00+00:00"],
            "availability_level": 1,
        }
    )
    initial = Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert MeetingAvailability.objects.count() == 1
    Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert (
        Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
        != initial["version"]
    )
    other.refresh_from_db()
    assert other.availability_level == 0
    own = MeetingAvailability.objects.get(proposal=proposal, user=actor_scope.user)
    assert own.availability_level == 1
    detail = Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, proposal_id=proposal.pk)
    assert detail["slots"][0] == {
        "slot": "2040-06-10T19:00:00+00:00",
        "available": 1,
        "unavailable": 1,
        "your_level": 1,
    }
    assert detail["best_slots"][0]["score"] == 1
    assert detail["slot_count"] == 8
    json.dumps(detail)
    finalize = MeetingCommand(**{**request_data, "operation": "finalize_proposal", "proposal_id": proposal.pk})
    assert (
        "June discussion"
        in Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, finalize)["summary"]
    )
    result = Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, finalize)
    meeting = Meeting.objects.get(pk=result["meeting_id"])
    assert meeting.proposal_id == proposal.pk and meeting.in_charge_user_id == proposal.created_by_id
    proposal.refresh_from_db()
    assert proposal.status == MeetingProposal.Status.SCHEDULED
    with pytest.raises(ValidationError, match="Only open or closed"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, finalize)
    delete = MeetingCommand(operation="delete_proposal", proposal_id=proposal.pk)
    assert (
        "meeting remains"
        in Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, delete)["summary"]
    )
    Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, delete)
    assert not MeetingAvailability.objects.exists()
    meeting.refresh_from_db()
    assert meeting.proposal_id is None


def test_proposal_edits_preserve_responses_reject_destructive_changes(actor_scope, proposal, proposal_data):
    """Metadata/deadline edits retain responses; changes to dates/range/zone fail safely."""
    MeetingAvailability.objects.create(
        proposal=proposal, user=actor_scope.user, datetime=datetime(2040, 6, 10, 19, tzinfo=UTC), availability_level=1
    )
    edit_data = {**proposal_data, "operation": "update_proposal", "proposal_id": proposal.pk, "title": "New title"}
    edit = MeetingCommand(**edit_data)
    assert (
        "responses retained"
        in Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, edit)["summary"]
    )
    Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, edit)
    proposal.refresh_from_db()
    assert proposal.title == "New title"
    assert MeetingAvailability.objects.count() == 1
    for changes in (
        {"time_start": "18:00"},
        {"selected_dates": ["2040-06-11"]},
        {"timezone": "America/New_York", "closes_at": "2040-06-09T15:00:00-04:00"},
    ):
        with pytest.raises(ValidationError, match="has responses"):
            Meeting.objects.preview_agent_change(
                actor_scope.book_club, actor_scope.user, MeetingCommand(**{**edit_data, **changes})
            )
        with pytest.raises(ValidationError, match="has responses"):
            Meeting.objects.execute_agent_change(
                actor_scope.book_club, actor_scope.user, MeetingCommand(**{**edit_data, **changes})
            )
    assert MeetingAvailability.objects.count() == 1


def test_proposal_edit_without_responses_and_delete(actor_scope, proposal, proposal_data):
    """Unanswered schedules are replaceable and deletion matches the application."""
    Meeting.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        MeetingCommand(
            **{
                **proposal_data,
                "operation": "update_proposal",
                "proposal_id": proposal.pk,
                "time_start": "18:00",
            }
        ),
    )
    proposal.refresh_from_db()
    assert proposal.time_start == time(18)
    Meeting.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, MeetingCommand(operation="delete_proposal", proposal_id=proposal.pk)
    )
    assert not MeetingProposal.objects.exists()


@pytest.mark.parametrize(
    "instant,zone",
    [
        ("2040-03-11T02:30:00-05:00", "America/New_York"),
        ("2040-06-10T19:00:00+00:00", "America/New_York"),
        ("2040-06-10T19:00:00+00:00", "Not/AZone"),
    ],
)
def test_invalid_meeting_timezone_or_dst(actor_scope, request_data, instant, zone):
    """Invalid zone and nonexistent/mismatched wall offsets are never guessed."""
    command = MeetingCommand(**{**request_data, "meeting_at": instant, "timezone": zone})
    with pytest.raises(ValidationError, match=r"timezone|IANA|DST"):
        Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    with pytest.raises(ValidationError):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert not Meeting.objects.exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"meeting_at": "2040-06-10T19:00:00"},
        {"timezone": None},
        {"book_id": None},
        {"proposal_id": uuid4()},
        {"user_id": 1},
        {"club_id": uuid4()},
        {"meeting_location": "x" * 501},
    ],
)
def test_command_rejects_missing_naive_irrelevant_or_unbounded(request_data, changes):
    """The immutable typed command refuses identity overrides and irrelevant fields."""
    with pytest.raises(CommandValidationError):
        MeetingCommand(**{**request_data, **changes})


def test_command_frozen_and_normalized(proposal_data):
    """Fields cannot change after preview and duplicate dates have one spelling."""
    command = MeetingCommand(**{**proposal_data, "selected_dates": ["2040-06-11", "2040-06-10", "2040-06-10"]})
    assert tuple(value.isoformat() for value in command.selected_dates) == ("2040-06-10", "2040-06-11")
    with pytest.raises(CommandValidationError):
        command.title = "changed"
    with pytest.raises(CommandValidationError):
        MeetingCommand.model_validate(
            {"operation": "set_availability", "proposal_id": uuid4(), "slots": [], "availability_level": 1}
        )


@pytest.mark.parametrize(
    "day,start,end",
    [
        ("2040-03-11", "01:00", "04:00"),
        ("2040-11-04", "00:00", "03:00"),
    ],
)
def test_proposal_dst_gap_and_fold_rejected(actor_scope, proposal_data, day, start, end):
    """Calendar ranges spanning nonexistent or ambiguous local slots are invalid."""
    command = MeetingCommand(
        **{
            **proposal_data,
            "selected_dates": [day],
            "time_start": start,
            "time_end": end,
            "timezone": "America/New_York",
            "closes_at": "2040-01-01T12:00:00-05:00",
        }
    )
    with pytest.raises(ValidationError, match="ambiguous/nonexistent DST"):
        Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert not MeetingProposal.objects.exists()


def test_proposal_explicit_zone_independent_of_override(actor_scope, proposal_data):
    """Persisted zone survives request-local zone overrides, without hidden state."""
    command = MeetingCommand(
        **{**proposal_data, "timezone": "America/New_York", "closes_at": "2040-06-09T15:00:00-04:00"}
    )
    result = Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    proposal = MeetingProposal.objects.get(pk=result["proposal_id"])
    assert proposal.timezone == "America/New_York"
    with timezone.override("Asia/Tokyo"):
        detail = Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, proposal_id=proposal.pk)
        assert detail["slots"][0]["slot"] == "2040-06-10T19:00:00-04:00"
        assert not detail["legacy_timezone"]


def test_legacy_proposal_read_only_timezone(actor_scope, meeting_proposal, notifications):
    """Legacy blank zones are explicitly identified and never transitioned by preview."""
    meeting_proposal.closes_at = timezone.now() - timedelta(hours=1)
    meeting_proposal.save(update_fields=["closes_at"])
    command = MeetingCommand(operation="delete_proposal", proposal_id=meeting_proposal.pk)
    preview = Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert "UTC (legacy app timezone)" in preview["summary"]
    detail = Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, proposal_id=meeting_proposal.pk)
    assert detail["legacy_timezone"]
    meeting_proposal.refresh_from_db()
    assert meeting_proposal.status == MeetingProposal.Status.OPEN
    assert meeting_proposal.timezone == ""
    notifications.assert_not_called()


@pytest.mark.parametrize("status", ["draft", "closed", "cancelled", "scheduled"])
def test_availability_current_state_checked(actor_scope, proposal, status):
    """Availability uses current status and cannot write to any inactive proposal."""
    proposal.status = status
    proposal.save(update_fields=["status"])
    command = MeetingCommand.model_validate(
        {
            "operation": "set_availability",
            "proposal_id": proposal.pk,
            "slots": ["2040-06-10T19:00:00+00:00"],
            "availability_level": 1,
        }
    )
    with pytest.raises(ValidationError, match="no longer accepts"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert not MeetingAvailability.objects.exists()


def test_expired_availability_and_invalid_slots(actor_scope, proposal, request_data):
    """Foreign grid instants, sub-slot times and expired response deadlines fail."""
    for slot in ("2040-06-11T19:00:00+00:00", "2040-06-10T19:01:00+00:00"):
        availability = MeetingCommand.model_validate(
            {"operation": "set_availability", "proposal_id": proposal.pk, "slots": [slot], "availability_level": 1}
        )
        finalize = MeetingCommand(
            **{**request_data, "operation": "finalize_proposal", "proposal_id": proposal.pk, "meeting_at": slot}
        )
        with pytest.raises(ValidationError, match="exact slots"):
            Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, availability)
        with pytest.raises(ValidationError, match="exact slots"):
            Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, finalize)
    proposal.closes_at = timezone.now() - timedelta(minutes=1)
    proposal.save(update_fields=["closes_at"])
    with pytest.raises(ValidationError, match="no longer accepts"):
        Meeting.objects.execute_agent_change(
            actor_scope.book_club,
            actor_scope.user,
            MeetingCommand.model_validate(
                {
                    "operation": "set_availability",
                    "proposal_id": proposal.pk,
                    "slots": ["2040-06-10T19:00:00+00:00"],
                    "availability_level": 0,
                }
            ),
        )


def test_closed_finalize_and_linked_duplicate_guard(actor_scope, proposal, request_data):
    """Closed status is allowed but an existing linked meeting always blocks another."""
    proposal.status = MeetingProposal.Status.CLOSED
    proposal.save(update_fields=["status"])
    command = MeetingCommand(**{**request_data, "operation": "finalize_proposal", "proposal_id": proposal.pk})
    Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    proposal.status = MeetingProposal.Status.OPEN
    proposal.save(update_fields=["status"])
    with pytest.raises(ValidationError, match="already has a meeting"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert Meeting.objects.count() == 1


@pytest.mark.parametrize("attribute,value", [("is_active", False)])
def test_execute_rechecks_contact_after_preview(actor_scope, request_data, attribute, value):
    """A preview is not authority when actor_scope/account eligibility changes."""
    command = MeetingCommand(**request_data)
    Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    target = actor_scope.user
    setattr(target, attribute, value)
    target.save(update_fields=[attribute])
    with pytest.raises(PermissionDenied):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    with pytest.raises(PermissionDenied):
        Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)
    assert not Meeting.objects.exists()


def test_membership_rechecked(actor_scope, request_data, settings):
    """Removed membership cannot execute an old preview."""
    command = MeetingCommand(**request_data)
    Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    BookClubMembership.objects.filter(user=actor_scope.user, book_club=actor_scope.book_club).delete()
    with pytest.raises(PermissionDenied):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)


def test_member_can_only_set_own_availability(actor_scope, other_membership, proposal, request_data):
    """Even superusers with member role cannot manage meetings through the pilot."""
    actor_scope.user = other_membership.user
    other_membership.user.is_superuser = True
    other_membership.user.save(update_fields=["is_superuser"])
    with pytest.raises(PermissionDenied, match="role cannot manage"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, MeetingCommand(**request_data))
    Meeting.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        MeetingCommand.model_validate(
            {
                "operation": "set_availability",
                "proposal_id": proposal.pk,
                "slots": ["2040-06-10T19:00:00+00:00"],
                "availability_level": 1,
            }
        ),
    )
    assert MeetingAvailability.objects.get().user_id == other_membership.user_id


def test_foreign_resources_and_books_not_selectable(actor_scope, other_user, second_book, request_data, proposal_data):
    """No global resource or book lookup leaks a foreign club's data."""
    foreign = BookClub.objects.create_with_admin(name="Other club", admin_user=other_user)
    meeting = Meeting.objects.create(
        book_club=foreign, in_charge_user=other_user, book=second_book, meeting_at=datetime(2040, 6, 10, 19, tzinfo=UTC)
    )
    proposal = MeetingProposal.objects.create_with_slots(
        book_club=foreign,
        created_by=other_user,
        title="Foreign proposal",
        selected_dates=["2040-06-10"],
        time_start=time(19),
        time_end=time(21),
        closes_at=datetime(2040, 6, 9, 19, tzinfo=UTC),
    )
    for command in (
        MeetingCommand(operation="delete_meeting", meeting_id=meeting.pk),
        MeetingCommand(operation="delete_proposal", proposal_id=proposal.pk),
    ):
        with pytest.raises(ValidationError, match="not found in your club"):
            Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
        with pytest.raises(ValidationError):
            Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    with pytest.raises(ValidationError):
        Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, meeting_id=meeting.pk)
    with pytest.raises(ValidationError):
        Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, proposal_id=proposal.pk)
    with pytest.raises(ValidationError, match="Select a valid choice"):
        Meeting.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, MeetingCommand(**{**request_data, "book_id": second_book.pk})
        )
    assert Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)["meetings"] == []
    assert Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)["proposals"] == []


def test_fingerprint_book_proposal_and_availability_state(actor_scope, proposal, request_data, book):
    """Confirmation hashes include book metadata, proposal state and responses."""
    command = MeetingCommand(**{**request_data, "operation": "finalize_proposal", "proposal_id": proposal.pk})
    version = Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
    book.title = "New book title"
    book.save(update_fields=["title"])
    next_version = Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
    assert next_version != version
    proposal.description = "Changed description"
    proposal.save(update_fields=["description"])
    assert (
        Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
        != next_version
    )


def test_transaction_rollback_drops_mutation_and_notification(
    actor_scope, request_data, notifications, django_capture_on_commit_callbacks
):
    """Standalone nested atomic use respects the caller's outer rollback."""
    with django_capture_on_commit_callbacks(execute=True), transaction.atomic():
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, MeetingCommand(**request_data))
        transaction.set_rollback(True)
    assert not Meeting.objects.exists()
    notifications.assert_not_called()


def test_bounded_pagination(actor_scope, request_data, proposal_data):
    """Lists cap at 20 and detail slot grids cap at 100; all output is JSON-ready."""
    for _ in range(21):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, MeetingCommand(**request_data))
    listing = Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)
    assert len(listing["meetings"]) == 20 and listing["next_offset"] == 20
    assert len(Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, offset=20)["meetings"]) == 1
    result = Meeting.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        MeetingCommand(
            **{
                **proposal_data,
                "selected_dates": ["2040-06-10", "2040-06-11"],
                "time_start": "00:00",
                "time_end": "23:00",
            }
        ),
    )
    detail = Meeting.objects.inspect_for_agent(
        actor_scope.book_club, actor_scope.user, proposal_id=UUID(result["proposal_id"])
    )
    assert len(detail["slots"]) == 100 and detail["next_offset"] == 100
    assert (
        len(
            Meeting.objects.inspect_for_agent(
                actor_scope.book_club, actor_scope.user, proposal_id=UUID(result["proposal_id"]), offset=100
            )["slots"]
        )
        == 84
    )
    for offset in (-1, 10001, True):
        with pytest.raises(ValidationError, match="Offset"):
            Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, offset=offset)
    with pytest.raises(ValidationError, match="not both"):
        Meeting.objects.inspect_for_agent(
            actor_scope.book_club, actor_scope.user, meeting_id=uuid4(), proposal_id=uuid4()
        )
    json.dumps(listing)
    json.dumps(detail)


def test_manager_role_is_supported_and_revocation_blocks_old_preview(actor_scope, request_data, other_membership):
    """The actual manager role works; a preview cannot survive role demotion."""
    other_membership.grant_admin(granted_by_user=actor_scope.user)
    membership = BookClubMembership.objects.get(user=actor_scope.user, book_club=actor_scope.book_club)
    membership.make_manager(changed_by_user=actor_scope.user)
    command = MeetingCommand(**request_data)
    Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    membership.demote_to_member(changed_by_user=actor_scope.user)
    with pytest.raises(PermissionDenied, match="role cannot manage"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert Meeting.objects.count() == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"selected_dates": ["2000-01-01"]},
        {"time_start": "21:00", "time_end": "19:00"},
        {"closes_at": "2000-01-01T19:00:00+00:00"},
    ],
)
def test_proposal_forms_validate_calendar_inputs(actor_scope, proposal_data, changes):
    """Production proposal form validates dates, deadline and range on both paths."""
    command = MeetingCommand(**{**proposal_data, **changes})
    with pytest.raises(ValidationError):
        Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    with pytest.raises(ValidationError):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert not MeetingProposal.objects.exists()


def test_proposal_date_bound_uses_club_configuration(actor_scope, proposal_data):
    """A club's smaller scheduling limit is respected rather than just the tool cap."""
    config = actor_scope.book_club.get_configuration()
    config.max_meeting_proposal_dates = 1
    config.save(update_fields=["max_meeting_proposal_dates"])
    command = MeetingCommand(**{**proposal_data, "selected_dates": ["2040-06-10", "2040-06-11"]})
    with pytest.raises(ValidationError, match="more than 1"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)


def test_past_finalize_slot_rejected(actor_scope, proposal, request_data):
    """Even closed proposals cannot produce meetings in the past."""
    proposal.selected_dates = ["2000-01-01"]
    proposal.status = MeetingProposal.Status.CLOSED
    proposal.save(update_fields=["selected_dates", "status"])
    command = MeetingCommand(
        **{
            **request_data,
            "operation": "finalize_proposal",
            "proposal_id": proposal.pk,
            "meeting_at": "2000-01-01T19:00:00+00:00",
        }
    )
    with pytest.raises(ValidationError, match="future"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert not Meeting.objects.exists()


def test_persisted_meeting_fingerprint_has_no_clock(actor_scope, request_data, monkeypatch):
    """Passing seconds alone do not stale a still-valid confirmation."""
    result = Meeting.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, MeetingCommand(**request_data)
    )
    command = MeetingCommand(**{**request_data, "operation": "update_meeting", "meeting_id": result["meeting_id"]})
    first = Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now + timedelta(seconds=1))
    assert Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command) == first
    Meeting.objects.filter(pk=result["meeting_id"]).update(meeting_location="Moved")
    assert (
        Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
        != first["version"]
    )


def test_deletion_preview_does_not_delete_responses(actor_scope, proposal, notifications):
    """Destructive previews never mutate or deliver a notification."""
    MeetingAvailability.objects.create(
        proposal=proposal, user=actor_scope.user, datetime=datetime(2040, 6, 10, 19, tzinfo=UTC), availability_level=1
    )
    original = list(MeetingProposal.objects.values())
    command = MeetingCommand(operation="delete_proposal", proposal_id=proposal.pk)
    assert (
        "All availability is deleted"
        in Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["summary"]
    )
    assert list(MeetingProposal.objects.values()) == original
    assert MeetingAvailability.objects.count() == 1
    notifications.assert_not_called()


def test_shared_manager_api_without_contact(user, book_club, request_data):
    """The reusable manager domain needs no pilot/actor_scope model or HTTP request."""
    command = MeetingCommand(**request_data)
    normalized = command.model_dump(mode="json", exclude_unset=True, exclude_none=True)
    assert MeetingCommand.model_validate(normalized) == command
    preview = Meeting.objects.preview_agent_change(book_club, user, command)
    assert not Meeting.objects.exists()
    result = Meeting.objects.execute_agent_change(book_club, user, command)
    assert result["summary"] == preview["summary"]
    detail = Meeting.objects.inspect_for_agent(book_club, user, meeting_id=UUID(result["meeting_id"]))
    assert detail["meeting_id"] == result["meeting_id"]
    type(user).objects.filter(pk=user.pk).update(is_active=False)
    with pytest.raises(PermissionDenied, match="Active account"):
        Meeting.objects.execute_agent_change(book_club, user, command)


def test_manage_permission_required_even_with_admin_role(actor_scope, request_data):
    """A role label alone cannot bypass the actual object's manage-meetings permission."""
    command = MeetingCommand(**request_data)
    Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    membership = BookClubMembership.objects.get(user=actor_scope.user, book_club=actor_scope.book_club)
    remove_perm("core.manage_meetings", membership.role.group, actor_scope.book_club)
    with pytest.raises(PermissionDenied, match="role cannot manage"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert not Meeting.objects.exists()


def _rsvp(meeting, response) -> MeetingCommand:
    return MeetingCommand.model_validate({"operation": "set_rsvp", "meeting_id": meeting.pk, "rsvp": response})


def test_rsvp_sets_only_own_answer_and_shows_in_reads(actor_scope, upcoming_meeting, other_membership):
    """set_rsvp replaces only the actor's answer; reads list everyone's answers by username."""
    MeetingRSVP.objects.set_response(upcoming_meeting, other_membership.user, "maybe")
    preview = Meeting.objects.preview_agent_change(
        actor_scope.book_club, actor_scope.user, _rsvp(upcoming_meeting, "going")
    )
    assert "Only your own RSVP changes" in preview["summary"]
    result = Meeting.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, _rsvp(upcoming_meeting, "going")
    )
    assert result["your_rsvp"] == "going"
    Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, _rsvp(upcoming_meeting, "not_going"))
    assert MeetingRSVP.objects.get(user=actor_scope.user).response == "not_going"
    assert MeetingRSVP.objects.get(user=other_membership.user).response == "maybe"
    assert MeetingRSVP.objects.count() == 2
    detail = Meeting.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, meeting_id=upcoming_meeting.pk)
    assert detail["rsvps"] == {"going": [], "maybe": ["otheruser"], "not_going": ["testuser"]}
    assert detail["your_rsvp"] == "not_going"
    listing = Meeting.objects.inspect_for_agent(actor_scope.book_club, other_membership.user)
    assert listing["meetings"][0]["your_rsvp"] == "maybe"
    json.dumps(detail)
    json.dumps(listing)


def test_rsvp_changes_fingerprint(actor_scope, upcoming_meeting, other_membership):
    """Another member's new answer changes the meeting's version."""
    command = _rsvp(upcoming_meeting, "going")
    before = Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
    MeetingRSVP.objects.set_response(upcoming_meeting, other_membership.user, "going")
    assert Meeting.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"] != before


def test_regular_member_can_rsvp_but_not_manage(actor_scope, upcoming_meeting, other_membership, request_data):
    """RSVP is open to every member, while meeting changes still need a manager."""
    member = other_membership.user
    with pytest.raises(PermissionDenied, match="role cannot manage"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, member, MeetingCommand(**request_data))
    Meeting.objects.execute_agent_change(actor_scope.book_club, member, _rsvp(upcoming_meeting, "maybe"))
    assert MeetingRSVP.objects.get().user == member


def test_rsvp_rejects_past_foreign_and_bad_input(actor_scope, meeting, other_user):
    """Past meetings, other clubs' meetings, missing answers and unknown answers are refused."""
    with pytest.raises(ValidationError, match="already happened"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, _rsvp(meeting, "going"))
    other_club = BookClub.objects.create_with_admin(name="Other club", admin_user=other_user)
    Meeting.objects.filter(pk=meeting.pk).update(book_club=other_club, meeting_at=timezone.now() + timedelta(days=3))
    with pytest.raises(ValidationError, match="not found in your club"):
        Meeting.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, _rsvp(meeting, "going"))
    with pytest.raises(CommandValidationError):
        MeetingCommand.model_validate({"operation": "set_rsvp", "meeting_id": meeting.pk})
    with pytest.raises(CommandValidationError):
        _rsvp(meeting, "definitely")
    with pytest.raises(CommandValidationError):
        MeetingCommand.model_validate({"operation": "set_rsvp", "meeting_id": meeting.pk, "rsvp": "going", "slots": []})
    assert not MeetingRSVP.objects.exists()
