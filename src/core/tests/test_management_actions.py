"""Frozen previews and exactly-once transactional management outcomes."""

from datetime import timedelta
from typing import cast
from unittest.mock import Mock

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core import management_actions
from core.management_actions import ActionKind, ChangeRequest
from core.models import BookClubPoll, ManagementAction


@pytest.fixture(autouse=True)
def enable_writes(settings):
    """Enable explicit proposals in these manager tests, not globally."""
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


@pytest.fixture
def action(user, book_club, change):
    """Persist a preview through the actual shared manager."""
    return ManagementAction.objects.propose(user, book_club, change, request_key="request-1")


def test_propose_is_read_only_and_idempotent(user, book_club, change, action):
    """A retried request returns its original preview without making a poll."""
    repeated = ManagementAction.objects.propose(user, book_club, change, request_key="request-1")
    assert repeated.pk == action.pk
    assert ManagementAction.objects.count() == 1
    assert not BookClubPoll.objects.exists()
    assert action.as_preview()["token"] == action.token
    assert action.payload["title"] == "Next book"
    assert "books" not in action.payload


def test_changed_request_cannot_replace_preview(user, book_club, change, action):
    """Reusing a request key cannot silently replace already-shown arguments."""
    altered = ChangeRequest("poll", {**change.payload, "title": "Different"})
    with pytest.raises(ValidationError, match="different change"):
        ManagementAction.objects.propose(user, book_club, altered, request_key="request-1")
    action.refresh_from_db()
    assert action.payload["title"] == "Next book"


def test_confirmation_executes_frozen_payload_once(user, book_club, action):
    """Repeated approvals return the receipt without repeating the mutation."""
    first = ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    second = ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    assert first == second
    assert "Completed:" in first
    assert BookClubPoll.objects.count() == 1
    poll = BookClubPoll.objects.get()
    assert poll.title == "Next book"
    assert poll.book_club == book_club
    action.refresh_from_db()
    assert action.status == ManagementAction.Status.COMPLETED
    assert action.result["poll_id"] == str(poll.pk)
    assert action.completed_at is not None


def test_rejection_is_terminal(user, book_club, action):
    """A rejected proposal cannot execute on a later approval."""
    result = ManagementAction.objects.resolve(user, book_club, action.token, approve=False)
    assert "rejected" in result
    assert ManagementAction.objects.resolve(user, book_club, action.token, approve=True) == result
    assert not BookClubPoll.objects.exists()


def test_expired_confirmation(user, book_club, action):
    """Old approval tokens cannot execute delayed changes."""
    action.expires_at = timezone.now() - timedelta(seconds=1)
    action.save(update_fields=["expires_at"])
    result = ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    assert "expired" in result
    assert not BookClubPoll.objects.exists()


def test_stale_preview_does_not_mutate(user, book_club, action):
    """Changed resource/config state invalidates the preview."""
    book_club.name = "Changed club"
    book_club.save(update_fields=["name"])
    result = ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    assert "data changed" in result
    action.refresh_from_db()
    assert action.status == ManagementAction.Status.STALE
    assert not BookClubPoll.objects.exists()


def test_action_is_actor_scoped(user, book_club, action, other_user):
    """Knowing another member's token grants no access."""
    book_club.add_member(other_user, added_by_user=user)
    with pytest.raises(ValidationError, match="No matching"):
        ManagementAction.objects.get_for_actor(other_user, book_club, action.token)
    response = ManagementAction.objects.resolve(other_user, book_club, action.token, approve=True)
    assert "No matching" in response
    assert not BookClubPoll.objects.exists()


def test_management_kill_switch(user, book_club, change, action, settings):
    """Both preparation and execution enforce the backend write switch."""
    settings.MCP_WRITES_ENABLED = False
    with pytest.raises(ValidationError, match="disabled"):
        ManagementAction.objects.propose(user, book_club, change, request_key="disabled")
    with pytest.raises(ValidationError, match="disabled"):
        ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    assert not BookClubPoll.objects.exists()


def test_inactive_actor_cannot_approve(user, book_club, action):
    """Stale actor objects cannot bypass account deactivation."""
    type(user).objects.filter(pk=user.pk).update(is_active=False)
    with pytest.raises(PermissionDenied):
        ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    assert not BookClubPoll.objects.exists()


def test_revoked_role_blocks_confirmation(user, book_club, action):
    """A prior preview does not grant future management authority."""
    membership = book_club.get_membership(user)
    membership.role = book_club.get_role("member")
    membership.save(update_fields=["role"])
    response = ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    assert "permissions" in response
    assert not BookClubPoll.objects.exists()


def test_failure_rolls_back_operation_and_notifications(user, book_club, action, monkeypatch):
    """Partial writes and on-commit callbacks roll back while failure remains auditable."""
    notification = Mock()

    def fail(kind, payload, actor, club) -> dict:
        club.name = "Should roll back"
        club.save(update_fields=["name"])
        transaction.on_commit(notification)
        msg = "The operation failed validation."
        raise ValidationError(msg)

    monkeypatch.setattr(management_actions, "_execute", fail)
    response = ManagementAction.objects.resolve(user, book_club, action.token, approve=True)
    assert "Nothing was changed" in response
    book_club.refresh_from_db()
    assert book_club.name != "Should roll back"
    action.refresh_from_db()
    assert action.status == ManagementAction.Status.FAILED
    notification.assert_not_called()


def test_invalid_operation_rejected(user, book_club, change):
    """A stored action cannot use an unregistered operation family."""
    with pytest.raises(ValidationError, match="Unknown"):
        ManagementAction.objects.propose(
            user,
            book_club,
            ChangeRequest(cast("ActionKind", "unknown"), change.payload),
            request_key="unknown",
        )


def test_actor_request_keys_are_independent(user, book_club, change, other_user):
    """Idempotency keys belong to an actor and club, not the whole server."""
    first = ManagementAction.objects.propose(user, book_club, change, request_key="shared")
    book_club.add_member(other_user, added_by_user=user)
    membership = book_club.get_membership(other_user)
    membership.role = book_club.get_role("manager")
    membership.save(update_fields=["role"])
    second = ManagementAction.objects.propose(other_user, book_club, change, request_key="shared")
    assert second.pk != first.pk
