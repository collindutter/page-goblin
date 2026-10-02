"""Direct domain execution and atomic actor-scoped retry receipts."""

from datetime import timedelta
from typing import cast
from unittest.mock import Mock

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from pydantic import ValidationError as CommandValidationError

from core.management_actions import ActionKind, ChangeRequest
from core.models import BookClub, BookClubPoll, ManagementAction, Meeting
from core.poll_commands import PollCommand


@pytest.fixture(autouse=True)
def enable_writes(settings):
    """Enable direct writes in these manager tests, not globally."""
    settings.MCP_WRITES_ENABLED = True


@pytest.fixture
def change():
    """An explicit future poll with no inferred timing."""
    now = timezone.now()
    return ChangeRequest(
        "poll",
        {
            "operation": "create",
            "title": "Next book",
            "voting_type": "ranked_choice",
            "poll_opens_at": (now + timedelta(days=1)).isoformat(),
            "poll_closes_at": (now + timedelta(days=2)).isoformat(),
            "timezone": "UTC",
        },
    )


def test_execute_immediately(user, book_club, change):
    """One call performs the real domain mutation and persists a flat receipt."""
    result = ManagementAction.objects.execute(user, book_club, change, request_key="request-1")
    poll = BookClubPoll.objects.get()
    receipt = ManagementAction.objects.get()
    assert poll.title == "Next book"
    assert poll.book_club == book_club
    assert result["poll_id"] == str(poll.pk)
    assert result["request_key"] == "request-1"
    assert str(result["summary"]).startswith("Completed: ")
    assert receipt.result == result
    assert receipt.completed_at is not None
    assert receipt.payload == PollCommand.model_validate(change.payload).model_dump(
        mode="json", exclude_unset=True, exclude_none=True
    )
    assert "books" not in receipt.payload


def test_normalized_retry_returns_historical_receipt(user, book_club, change):
    """Normalization and later resource changes do not cause repeat execution."""
    first = ManagementAction.objects.execute(user, book_club, change, request_key="retry")
    BookClubPoll.objects.update(title="Later title", status=BookClubPoll.Status.CANCELLED)
    normalized = ChangeRequest("poll", {**change.payload, "title": " Next book "})
    second = ManagementAction.objects.execute(user, book_club, normalized, request_key="retry")
    assert second == first
    assert BookClubPoll.objects.count() == 1
    assert BookClubPoll.objects.get().title == "Later title"
    assert ManagementAction.objects.count() == 1


def test_meeting_executes_and_retries_after_deletion(user, book_club, meeting):
    """Meeting dispatch executes directly and a deleted resource still has a receipt."""
    meeting_change = ChangeRequest("meeting", {"operation": "delete_meeting", "meeting_id": str(meeting.pk)})
    first = ManagementAction.objects.execute(user, book_club, meeting_change, request_key="meeting")
    assert not Meeting.objects.filter(pk=meeting.pk).exists()
    assert ManagementAction.objects.get().kind == "meeting"
    assert ManagementAction.objects.execute(user, book_club, meeting_change, request_key="meeting") == first


def test_changed_payload_conflicts(user, book_club, change):
    """An existing key cannot identify different normalized arguments."""
    ManagementAction.objects.execute(user, book_club, change, request_key="same")
    altered = ChangeRequest("poll", {**change.payload, "title": "Different"})
    with pytest.raises(ValidationError, match="different change"):
        ManagementAction.objects.execute(user, book_club, altered, request_key="same")
    assert BookClubPoll.objects.count() == ManagementAction.objects.count() == 1


def test_changed_kind_conflicts(user, book_club, change):
    """Even a valid different command family cannot reuse a key."""
    ManagementAction.objects.create(
        user=user,
        book_club=book_club,
        request_key="same",
        kind="meeting",
        payload={},
        result={"summary": "historical"},
        completed_at=timezone.now(),
    )
    with pytest.raises(ValidationError, match="different change"):
        ManagementAction.objects.execute(user, book_club, change, request_key="same")
    assert not BookClubPoll.objects.exists()


def test_request_keys_are_actor_and_club_scoped(user, book_club, change, other_user):
    """The same key independently executes for another manager or club."""
    first = ManagementAction.objects.execute(user, book_club, change, request_key="shared")
    book_club.add_member(other_user, added_by_user=user)
    membership = book_club.get_membership(other_user)
    membership.role = book_club.get_role("manager")
    membership.save(update_fields=["role"])
    second = ManagementAction.objects.execute(other_user, book_club, change, request_key="shared")
    other_club = BookClub.objects.create_with_admin(name="Other club", admin_user=user)
    third = ManagementAction.objects.execute(user, other_club, change, request_key="shared")
    assert len({first["poll_id"], second["poll_id"], third["poll_id"]}) == 3
    assert ManagementAction.objects.count() == 3


def test_disabled_writes_block_new_and_retry(user, book_club, change, settings):
    """Backend policy is checked even when the receipt already exists."""
    ManagementAction.objects.execute(user, book_club, change, request_key="existing")
    settings.MCP_WRITES_ENABLED = False
    for key in ("existing", "new"):
        with pytest.raises(ValidationError, match="disabled"):
            ManagementAction.objects.execute(user, book_club, change, request_key=key)
    assert BookClubPoll.objects.count() == ManagementAction.objects.count() == 1


@pytest.mark.parametrize("denial", ["inactive", "demo", "nonmember", "role"])
def test_actor_denial(user, book_club, change, other_user, denial):
    """Fresh active membership and canonical role checks cannot be bypassed."""
    actor = user
    if denial == "inactive":
        type(user).objects.filter(pk=user.pk).update(is_active=False)
    elif denial == "demo":
        type(user).objects.filter(pk=user.pk).update(is_demo=True)
    elif denial == "nonmember":
        actor = other_user
    else:
        membership = book_club.get_membership(user)
        membership.role = book_club.get_role("member")
        membership.save(update_fields=["role"])
    with pytest.raises(PermissionDenied):
        ManagementAction.objects.execute(actor, book_club, change, request_key="denied")
    assert not BookClubPoll.objects.exists()
    assert not ManagementAction.objects.exists()


def test_failure_rolls_back_and_key_can_retry(user, book_club, change, monkeypatch):
    """Partial domain writes and delivery callbacks roll back without reserving the key."""
    notification = Mock()
    original_name = book_club.name

    def fail(club, actor, command) -> dict:
        club.name = "Should roll back"
        club.save(update_fields=["name"])
        transaction.on_commit(notification)
        msg = "The operation failed validation."
        raise ValidationError(msg)

    with monkeypatch.context() as patch:
        patch.setattr(BookClubPoll.objects, "execute_agent_change", fail)
        with pytest.raises(ValidationError, match="failed validation"):
            ManagementAction.objects.execute(user, book_club, change, request_key="retry")
    book_club.refresh_from_db()
    assert book_club.name == original_name
    assert not ManagementAction.objects.exists()
    notification.assert_not_called()
    result = ManagementAction.objects.execute(user, book_club, change, request_key="retry")
    assert result["poll_id"] == str(BookClubPoll.objects.get().pk)
    assert ManagementAction.objects.count() == 1


def test_incomplete_legacy_receipt_rejected(user, book_club, change):
    """A legacy preview is never silently turned into a direct mutation."""
    ManagementAction.objects.create(
        user=user,
        book_club=book_club,
        request_key="legacy",
        kind=change.kind,
        payload=PollCommand.model_validate(change.payload).model_dump(
            mode="json", exclude_unset=True, exclude_none=True
        ),
    )
    with pytest.raises(ValidationError, match="fresh key"):
        ManagementAction.objects.execute(user, book_club, change, request_key="legacy")
    assert not BookClubPoll.objects.exists()
    assert ManagementAction.objects.get().completed_at is None


@pytest.mark.parametrize("key", ["", " ", "x" * 513])
def test_request_key_bounds(user, book_club, change, key):
    """Empty and unbounded request keys do not reserve receipts."""
    with pytest.raises(ValidationError, match="bounded request key"):
        ManagementAction.objects.execute(user, book_club, change, request_key=key)
    assert not ManagementAction.objects.exists()


def test_payload_bounds_and_unknown_kind(user, book_club, change):
    """Command field bounds and registered dispatch are enforced before writing."""
    with pytest.raises(CommandValidationError):
        ManagementAction.objects.execute(
            user, book_club, ChangeRequest("poll", {**change.payload, "title": "x" * 256}), request_key="invalid"
        )
    with pytest.raises(ValidationError, match="Unknown"):
        ManagementAction.objects.execute(
            user, book_club, ChangeRequest(cast("ActionKind", "unknown"), change.payload), request_key="unknown"
        )
    assert not ManagementAction.objects.exists()
