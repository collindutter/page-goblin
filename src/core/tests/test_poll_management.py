"""Exercise the actual agent poll domain with ORM objects and isolated notification sinks."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from actstream.models import Action
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from pydantic import ValidationError as CommandValidationError

from core import poll_management
from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubPoll,
    BookClubPollOption,
    BookClubRating,
    CurrentBookPromise,
)
from core.notifications.models import SentReminderRecord
from core.poll_commands import PollBook, PollCommand


@pytest.fixture
def actor_scope(user, book_club, settings, monkeypatch):
    """Allow only a synthetic actor; notifications cannot leave the process."""
    monkeypatch.setattr("core.models.notify_book_club", Mock())
    monkeypatch.setattr("core.models.notify_user", Mock())
    monkeypatch.setattr("core.poll_management.notify_user", Mock())
    return SimpleNamespace(user=user, book_club=book_club)


@pytest.fixture
def create_command():
    """A normalized future UTC schedule with initial actor nominations."""
    return PollCommand(
        operation="create",
        title="Next read",
        voting_type="standard",
        timezone="UTC",
        poll_opens_at=timezone.now() + timedelta(days=1),
        poll_closes_at=timezone.now() + timedelta(days=2),
        books=(PollBook(title="First", author="Author"), PollBook(title="Second", author="Writer")),
    )


def _counts() -> tuple[int, ...]:
    return (
        Book.objects.count(),
        BookClubPoll.objects.count(),
        BookClubPollOption.objects.count(),
        Action.objects.count(),
        SentReminderRecord.objects.count(),
    )


def test_create_preview_is_stable_and_has_no_side_effects(actor_scope, create_command):
    """Preview validates real forms but neither inserts records nor emits notifications."""
    before = _counts()
    preview = BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, create_command)
    assert preview == BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, create_command)
    assert len(preview["version"]) == 64
    assert len(preview["summary"]) < 1400
    assert "First" in preview["summary"]
    assert "UTC" in preview["summary"]
    assert _counts() == before
    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, create_command)
    poll = BookClubPoll.objects.get(pk=result["poll_id"])
    assert poll.title == "Next read"
    assert poll.status == "draft"
    assert poll.options.count() == 2
    assert poll.options.first().added_by_user == actor_scope.user


def test_direct_execution_is_not_limited_by_confirmation_size(actor_scope, create_command):
    """Valid tool data need not fit a text-message approval dialog."""
    command = PollCommand.model_validate(
        {
            **create_command.model_dump(mode="json", exclude_unset=True),
            "books": [{"title": f"{index} " + "T" * 180, "author": "A" * 90} for index in range(5)],
        }
    )
    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    poll = BookClubPoll.objects.get(pk=result["poll_id"])
    assert poll.options.count() == 5
    assert len(result["summary"]) > 1400


def test_full_lifecycle_and_own_ballot_update(actor_scope, create_command):
    """Use model voting, early transitions, election and current-book history end to end."""
    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, create_command)
    poll_id = UUID(str(result["poll_id"]))
    poll = BookClubPoll.objects.get(pk=poll_id)
    options = list(poll.options.all())
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="open", poll_id=poll_id)
    )
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="vote", poll_id=poll_id, ballot=(options[0].pk,))
    )
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="vote", poll_id=poll_id, ballot=(options[1].pk,))
    )
    assert poll.votes.count() == 1
    assert poll.votes.get().user_id == actor_scope.user.pk
    assert poll.votes.get().get_ranked_options() == [options[1]]
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="close", poll_id=poll_id)
    )
    before = _counts()
    preview = BookClubPoll.objects.preview_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="finalize", poll_id=poll_id)
    )
    assert "only at execution" in preview["summary"]
    assert _counts() == before
    finalized = BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="finalize", poll_id=poll_id)
    )
    actor_scope.book_club.refresh_from_db()
    assert finalized["book_id"] == str(options[1].book_id)
    assert actor_scope.book_club.current_book_id == options[1].book_id
    assert actor_scope.book_club.current_book_history.get().set_from_poll_id == poll_id
    with pytest.raises(ValidationError, match="already been finalized"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, PollCommand(operation="finalize", poll_id=poll_id)
        )


def test_update_duplicate_and_option_replacement(actor_scope, poll_option, poll, book):
    """Duplicate uses production manager and editing to another book never renames a shared book."""
    update = PollCommand(
        operation="update",
        poll_id=poll.pk,
        title="Updated",
        voting_type="standard",
        timezone="UTC",
        poll_opens_at=timezone.now() + timedelta(days=1),
        poll_closes_at=timezone.now() + timedelta(days=3),
    )
    BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, update)
    poll.refresh_from_db()
    assert poll.title == "Updated"
    assert poll.voting_type == "standard"
    duplicate = PollCommand(
        operation="duplicate",
        poll_id=poll.pk,
        title="Copy",
        timezone="UTC",
        poll_opens_at=timezone.now() + timedelta(days=4),
        poll_closes_at=timezone.now() + timedelta(days=5),
    )
    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, duplicate)
    copied = BookClubPoll.objects.get(pk=result["poll_id"])
    # The copy suggests the same book, so it shares the Book row instead of copying it
    assert copied.options.get().book_id == book.pk
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        PollCommand(
            operation="edit_option",
            poll_id=poll.pk,
            option_id=poll_option.pk,
            book=PollBook(title="Replacement", author="Replacement author", url="https://example.com"),
        ),
    )
    book.refresh_from_db()
    poll_option.refresh_from_db()
    assert book.title == "Test Book"
    assert poll_option.book_id != book.pk
    assert poll_option.book.title == "Replacement"
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        PollCommand(operation="remove_option", poll_id=poll.pk, option_id=poll_option.pk),
    )
    assert not poll.options.exists()
    assert Book.objects.filter(pk=book.pk).exists()


@pytest.mark.parametrize("operation", ["add_option", "edit_option", "remove_option", "update", "open"])
@pytest.mark.parametrize("status", ["active", "closed", "cancelled"])
def test_invalid_phases_cannot_mutate(actor_scope, poll, poll_option, create_command, operation, status):
    """Status is checked explicitly even when accepting-suggestions helper says true."""
    poll.status = status
    poll.save(update_fields=["status"])
    data = {"operation": operation, "poll_id": poll.pk}
    if operation == "update":
        data.update(create_command.model_dump(exclude_unset=True, exclude={"operation", "books"}))
    if operation in {"edit_option", "remove_option"}:
        data["option_id"] = poll_option.pk
    if operation in {"edit_option", "add_option"}:
        data["book"] = {"title": "New", "author": "Author"}
    before = _counts()
    with pytest.raises(ValidationError):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, PollCommand(**data))
    assert _counts() == before


@pytest.mark.parametrize("operation", ["edit_option", "remove_option"])
def test_cross_poll_option_is_rejected(actor_scope, poll, operation):
    """Arbitrary option IDs are not fetched outside the selected scoped poll."""
    command = {"operation": operation, "poll_id": poll.pk, "option_id": uuid4()}
    if operation == "edit_option":
        command["book"] = {"title": "New", "author": "Author"}
    with pytest.raises(ValidationError, match="Option not found"):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, PollCommand(**command))


def test_cross_club_and_inactive_user_denied(actor_scope, other_user):
    """Club scope and active actor_scope authorization are rechecked on every execute."""
    other_club = BookClub.objects.create_with_admin(name="Other", admin_user=other_user)
    other_poll = BookClubPoll.objects.create_poll(
        book_club=other_club,
        owned_by_user=other_user,
        voting_type="standard",
        poll_opens_at=timezone.now() + timedelta(days=1),
        poll_closes_at=timezone.now() + timedelta(days=2),
    )
    with pytest.raises(ValidationError, match="your club"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, PollCommand(operation="cancel", poll_id=other_poll.pk)
        )
    with pytest.raises(ValidationError, match="your club"):
        BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, other_poll.pk)
    actor_scope.user.is_active = False
    actor_scope.user.save(update_fields=["is_active"])
    with pytest.raises(PermissionDenied):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, PollCommand(operation="cancel", poll_id=other_poll.pk)
        )


def test_regular_superuser_cannot_manage(actor_scope, other_membership, other_user, create_command, settings):
    """Django's global superuser flag cannot replace the required membership role."""
    actor_scope.user = other_user
    other_user.is_superuser = True
    other_user.save(update_fields=["is_superuser"])
    with pytest.raises(PermissionDenied):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, create_command)


def test_member_own_nomination_quota_and_visibility(actor_scope, other_membership, other_user, poll, settings):
    """Member nomination rules and ownership use production eligibility checks."""
    config = actor_scope.book_club.get_configuration()
    assert config is not None
    config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER
    config.save(update_fields=["poll_suggestor_type"])
    actor_scope.user = other_user
    command = PollCommand(operation="add_option", poll_id=poll.pk, book=PollBook(title="Mine", author="Author"))
    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    inspected = BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, poll.pk)["polls"]
    assert isinstance(inspected, list)
    assert isinstance(inspected[0], dict)
    assert inspected[0]["title"] == poll.title
    with pytest.raises(PermissionDenied, match="another nomination"):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    own_option_id = UUID(str(result["option_id"]))
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        PollCommand(
            operation="edit_option",
            poll_id=poll.pk,
            option_id=own_option_id,
            book=PollBook(title="Edited", author="Author"),
        ),
    )
    foreign_option = BookClubPollOption.objects.create(
        poll=poll,
        book=Book.objects.create(title="Foreign", author="Author"),
        option_index=2,
    )
    with pytest.raises(PermissionDenied, match="own nomination"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club,
            actor_scope.user,
            PollCommand(operation="remove_option", poll_id=poll.pk, option_id=foreign_option.pk),
        )


def test_manual_random_selection_preview_and_fingerprint(actor_scope, poll, other_membership, monkeypatch):
    """Preview never draws randomly, and changing selected suggesters invalidates the version."""
    config = actor_scope.book_club.get_configuration()
    assert config is not None
    config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
    config.poll_suggestor_x = 1
    config.save(update_fields=["poll_suggestor_type", "poll_suggestor_x"])
    random_command = PollCommand(operation="random_suggesters", poll_id=poll.pk)
    random_draw = Mock(side_effect=AssertionError("Preview drew random selection"))
    monkeypatch.setattr("core.models.random.sample", random_draw)
    before = BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, random_command)
    assert not poll.selected_suggestors.exists()
    random_draw.assert_not_called()
    manual = PollCommand(operation="select_suggesters", poll_id=poll.pk, member_ids=(other_membership.user_id,))
    with pytest.raises(ValidationError, match="eligible members"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club,
            actor_scope.user,
            PollCommand(operation="select_suggesters", poll_id=poll.pk, member_ids=(999999,)),
        )
    BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, manual)
    assert list(poll.selected_suggestors.values_list("pk", flat=True)) == [other_membership.user_id]
    assert (
        BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, random_command)["version"]
        != before["version"]
    )
    random_draw.side_effect = lambda members, count: members[:count]
    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, random_command)
    selected_ids = result["selected_member_ids"]
    assert isinstance(selected_ids, list)
    assert len(selected_ids) == 1
    random_draw.assert_called_once()


def test_invalid_form_data_and_elapsed_deadline(actor_scope, poll, create_command):
    """Django forms validate URLs and schedules, and elapsed deadlines are checked again."""
    bad_url = PollCommand(
        operation="add_option", poll_id=poll.pk, book=PollBook(title="Book", author="Writer", url="not a URL")
    )
    with pytest.raises(ValidationError):
        BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, bad_url)
    past = create_command.model_dump(exclude_unset=True, exclude={"books"})
    past["poll_opens_at"] = timezone.now() - timedelta(days=1)
    with pytest.raises(ValidationError, match="future"):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, PollCommand(**past))
    command = PollCommand(operation="cancel", poll_id=poll.pk)
    BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    poll.poll_closes_at = timezone.now() - timedelta(seconds=1)
    poll.save(update_fields=["poll_closes_at"])
    with pytest.raises(ValidationError, match="unexpired"):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)


@pytest.mark.parametrize(
    "changes",
    [
        {"extra": "ignored"},
        {"ballot": []},
        {"poll_opens_at": "2030-01-01T12:00:00"},
        {"timezone": "Not/AZone"},
        {"timezone": "America/New_York", "poll_opens_at": "2030-03-10T02:30:00-05:00"},
    ],
)
def test_command_rejects_irrelevant_naive_and_dst_inputs(create_command, changes):
    """Frozen schema refuses misleading fields and nonexistent local times before ORM use."""
    data = create_command.model_dump(exclude={"books", "poll_id", "book", "option_id", "member_ids", "ballot"})
    data.update(changes)
    with pytest.raises(CommandValidationError):
        PollCommand(**data)


def test_ranked_ballot_validation_and_expired_vote(actor_scope, poll_with_options):
    """RCV ballots must include every actual option, sequentially ranked by production VoteForm."""
    poll = poll_with_options
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="open", poll_id=poll.pk)
    )
    ids = tuple(poll.options.values_list("pk", flat=True))
    with pytest.raises(ValidationError, match="All options"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, PollCommand(operation="vote", poll_id=poll.pk, ballot=ids[:1])
        )
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="vote", poll_id=poll.pk, ballot=ids)
    )
    assert [option.pk for option in poll.votes.get().get_ranked_options()] == list(ids)
    poll.poll_closes_at = timezone.now() - timedelta(seconds=1)
    poll.save(update_fields=["poll_closes_at"])
    with pytest.raises(ValidationError, match="not open"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, PollCommand(operation="vote", poll_id=poll.pk, ballot=ids)
        )


def test_fingerprint_changes_for_options_votes_config_current_book(actor_scope, poll_with_options, book):
    """Stable state, not wall-clock now, covers election and club dependencies."""
    poll = poll_with_options
    command = PollCommand(operation="cancel", poll_id=poll.pk)
    original = BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
    option = poll.options.first()
    option.book.title = "Changed"
    option.book.save(update_fields=["title"])
    changed = BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
    assert changed != original
    actor_scope.book_club.current_book = book
    actor_scope.book_club.save(update_fields=["current_book"])
    assert (
        BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
        != changed
    )
    config = actor_scope.book_club.get_configuration()
    config.poll_suggestor_x = 10
    config.save(update_fields=["poll_suggestor_x"])
    after_config = BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)[
        "version"
    ]
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="open", poll_id=poll.pk)
    )
    before_vote = BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        PollCommand(operation="vote", poll_id=poll.pk, ballot=tuple(poll.options.values_list("pk", flat=True))),
    )
    assert (
        BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)["version"]
        != before_vote
    )
    assert before_vote != after_config


def test_preview_finalize_does_not_close_history_or_compute_random_winner(actor_scope, poll_with_options, monkeypatch):
    """Finalization preview does not call a mutating history helper or guess a random winner."""
    poll = poll_with_options
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="open", poll_id=poll.pk)
    )
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club,
        actor_scope.user,
        PollCommand(operation="vote", poll_id=poll.pk, ballot=tuple(poll.options.values_list("pk", flat=True))),
    )
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="close", poll_id=poll.pk)
    )
    fail = Mock(side_effect=AssertionError("Forbidden preview call"))
    monkeypatch.setattr(BookClubPoll, "calculate_winner", fail)
    monkeypatch.setattr(BookClub, "get_book_pending_rating_closure", fail)
    before = list(actor_scope.book_club.current_book_history.values())
    BookClubPoll.objects.preview_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="finalize", poll_id=poll.pk)
    )
    assert list(actor_scope.book_club.current_book_history.values()) == before
    fail.assert_not_called()


def test_execute_rolls_back_with_outer_transaction(actor_scope, create_command):
    """Standalone atomic execution composes with the parent's outcome transaction."""
    before = _counts()
    with pytest.raises(RuntimeError), transaction.atomic():
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, create_command)
        msg = "Simulated outcome persistence failure"
        raise RuntimeError(msg)
    assert _counts() == before


def test_read_pages_and_hidden_drafts(actor_scope, create_command, other_membership, other_user):
    """History/list pagination is bounded; ordinary members cannot discover admin-only drafts."""
    for index in range(12):
        data = create_command.model_dump(exclude_unset=True)
        data["title"] = f"Poll {index}"
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, PollCommand(**data))
    page = BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)
    polls = page["polls"]
    assert isinstance(polls, list)
    assert len(polls) == 10
    assert page["next_offset"] == 10
    next_polls = BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, offset=10)["polls"]
    assert isinstance(next_polls, list)
    assert len(next_polls) == 2
    assert page["eligible_suggesters"]
    actor_scope.user = other_user
    assert BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)["polls"] == []
    draft = BookClubPoll.objects.first()
    assert draft is not None
    with pytest.raises(PermissionDenied, match="not visible"):
        BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, draft.pk)
    with pytest.raises(ValidationError, match="Offset"):
        BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user, offset=-1)


def test_missing_votes_options_and_cancellation_guards(actor_scope, poll):
    """Empty drafts cannot open, and canceled polls never finalize or accept nominations."""
    with pytest.raises(ValidationError, match="book options"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, PollCommand(operation="open", poll_id=poll.pk)
        )
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="cancel", poll_id=poll.pk)
    )
    poll.refresh_from_db()
    assert poll.status == "cancelled"
    for operation in ("cancel", "finalize", "close"):
        with pytest.raises(ValidationError):
            BookClubPoll.objects.execute_agent_change(
                actor_scope.book_club, actor_scope.user, PollCommand(operation=operation, poll_id=poll.pk)
            )


def test_vote_eligibility_and_invalid_standard_option(actor_scope, poll_with_options, other_membership, other_user):
    """The actor's real reading eligibility and scoped option form cannot be bypassed."""
    poll = poll_with_options
    poll.voting_type = "standard"
    poll.save(update_fields=["voting_type"])
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="open", poll_id=poll.pk)
    )
    with pytest.raises(ValidationError):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, PollCommand(operation="vote", poll_id=poll.pk, ballot=(uuid4(),))
        )
    config = actor_scope.book_club.get_configuration()
    assert config is not None
    config.voting_permission_type = BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK
    config.save(update_fields=["voting_permission_type"])
    actor_scope.book_club.current_book = poll.options.first().book
    actor_scope.book_club.save(update_fields=["current_book"])
    actor_scope.user = other_user
    with pytest.raises(PermissionDenied, match="rate"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club,
            actor_scope.user,
            PollCommand(operation="vote", poll_id=poll.pk, ballot=(poll.options.first().pk,)),
        )
    assert not poll.votes.exists()


def test_membership_revocation_after_preview(actor_scope, poll):
    """A previously valid preview is not authority to write after membership disappears."""
    command = PollCommand(operation="cancel", poll_id=poll.pk)
    BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    actor_scope.book_club.memberships.filter(user=actor_scope.user).delete()
    with pytest.raises(PermissionDenied):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    poll.refresh_from_db()
    assert poll.status == "draft"


def test_manual_notification_is_deferred_and_not_sent_on_rollback(
    actor_scope, poll, django_capture_on_commit_callbacks
):
    """Agent-owned manual selection delivery happens strictly after a successful commit."""
    notification = poll_management.notify_user
    assert isinstance(notification, Mock)
    config = actor_scope.book_club.get_configuration()
    assert config is not None
    config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
    config.poll_suggestor_x = 1
    config.save(update_fields=["poll_suggestor_type", "poll_suggestor_x"])
    command = PollCommand(operation="select_suggesters", poll_id=poll.pk, member_ids=(actor_scope.user.pk,))
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
        notification.assert_not_called()
    assert len(callbacks) == 1
    notification.assert_called_once()
    notification.reset_mock()
    with (
        django_capture_on_commit_callbacks(execute=True) as callbacks,
        pytest.raises(RuntimeError),
        transaction.atomic(),
    ):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
        msg = "Rollback"
        raise RuntimeError(msg)
    assert not callbacks
    notification.assert_not_called()


def test_roundtrip_frozen_request_and_json_outputs(actor_scope, create_command):
    """The parent's exclude-unset JSON persistence reconstructs exactly the immutable request."""
    normalized = create_command.model_dump(mode="json", exclude_unset=True)
    assert PollCommand.model_validate(normalized) == create_command
    with pytest.raises(CommandValidationError):
        create_command.title = "Changed"
    with pytest.raises(CommandValidationError):
        create_command.books[0].title = "Changed"
    json.dumps(BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, create_command))
    json.dumps(BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, create_command))
    json.dumps(BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user))


def test_duplicate_revalidates_copied_suggesters(actor_scope, poll, other_membership):
    """Duplication cannot preserve obsolete selections after eligibility/config changes."""
    config = actor_scope.book_club.get_configuration()
    assert config is not None
    config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
    config.poll_suggestor_x = 1
    config.save(update_fields=["poll_suggestor_type", "poll_suggestor_x"])
    poll.selected_suggestors.set([other_membership.user])
    command = PollCommand(
        operation="duplicate",
        poll_id=poll.pk,
        title="Copy",
        timezone="UTC",
        poll_opens_at=timezone.now() + timedelta(days=1),
        poll_closes_at=timezone.now() + timedelta(days=2),
    )
    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    copied = BookClubPoll.objects.get(pk=result["poll_id"])
    assert list(copied.selected_suggestors.values_list("pk", flat=True)) == [other_membership.user_id]
    other_membership.delete()
    before = _counts()
    with pytest.raises(ValidationError, match="fresh poll"):
        BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    with pytest.raises(ValidationError, match="fresh poll"):
        BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert _counts() == before


def test_manager_domain_functions_enforce_permissions_without_agent_contact(actor_scope, create_command, other_user):
    """Business authorization remains on the real model manager, not only the DM adapter."""
    manager = BookClubPoll.objects
    with pytest.raises(PermissionDenied, match="membership"):
        manager.execute_agent_change(actor_scope.book_club, other_user, create_command)
    result = manager.execute_agent_change(actor_scope.book_club, actor_scope.user, create_command)
    assert BookClubPoll.objects.filter(pk=result["poll_id"]).exists()
    assert manager.inspect_for_agent(actor_scope.book_club, actor_scope.user)["can_manage_polls"] is True


@pytest.fixture
def promise_poll(actor_scope, poll_with_options, other_membership, other_user):
    """An open standard poll in a club that asks members to rate the current book first.

    other_user hasn't rated the current book, so they can only vote by promising to finish it.
    """
    poll = poll_with_options
    poll.voting_type = "standard"
    poll.save(update_fields=["voting_type"])
    BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, PollCommand(operation="open", poll_id=poll.pk)
    )
    config = actor_scope.book_club.get_configuration()
    assert config is not None
    config.voting_permission_type = BookClubConfiguration.VotingPermissionType.READ_LAST_BOOK
    config.save(update_fields=["voting_permission_type"])
    actor_scope.book_club.set_current_book(
        book=Book.objects.create(title="Current Read", author="Author"), set_by_user=actor_scope.user
    )
    actor_scope.user = other_user
    return poll


def _promise_vote(poll, *, promise: bool) -> PollCommand:
    fields = {"operation": "vote", "poll_id": poll.pk, "ballot": (poll.options.first().pk,)}
    if promise:
        fields["promise_to_finish"] = True
    return PollCommand(**fields)


def test_vote_without_promise_explains_how_to_promise(actor_scope, promise_poll):
    """A member who needs a promise is told how to make one, and nothing is saved."""
    with pytest.raises(PermissionDenied, match="promise_to_finish"):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, _promise_vote(promise_poll, promise=False)
        )

    assert not promise_poll.votes.exists()
    assert not CurrentBookPromise.objects.exists()


def test_vote_with_promise_records_promise_and_marks_vote(actor_scope, promise_poll):
    """Promising through MCP saves the promise and marks the vote as resting on it, like the web form."""
    command = _promise_vote(promise_poll, promise=True)
    preview = BookClubPoll.objects.preview_agent_change(actor_scope.book_club, actor_scope.user, command)
    assert "You promise to finish 'Current Read'" in preview["summary"]
    assert not CurrentBookPromise.objects.exists()

    result = BookClubPoll.objects.execute_agent_change(actor_scope.book_club, actor_scope.user, command)

    assert result["promised_to_finish"] is True
    promise = CurrentBookPromise.objects.get(user=actor_scope.user)
    assert promise.book.title == "Current Read"
    assert promise_poll.votes.get(user=actor_scope.user).promise == promise
    assert [p.user for p in promise_poll.get_promised_votes()] == [actor_scope.user]


def test_promise_ignored_when_member_can_already_vote(actor_scope, promise_poll):
    """A member who has rated the book votes normally even if they send the promise."""
    BookClubRating.objects.create(
        book_club=actor_scope.book_club,
        book=actor_scope.book_club.current_book,
        rated_by_user=actor_scope.user,
        rating=4,
    )

    result = BookClubPoll.objects.execute_agent_change(
        actor_scope.book_club, actor_scope.user, _promise_vote(promise_poll, promise=True)
    )

    assert result["promised_to_finish"] is False
    assert not CurrentBookPromise.objects.exists()
    assert promise_poll.votes.get(user=actor_scope.user).promise is None


def test_promise_cannot_bypass_other_rules(actor_scope, promise_poll):
    """Under "rated X of the last Y", a promise doesn't help, so the vote is still refused."""
    config = actor_scope.book_club.get_configuration()
    config.voting_permission_type = BookClubConfiguration.VotingPermissionType.READ_X_OF_Y
    config.voting_permission_x = 1
    config.voting_permission_y = 1
    config.save()

    with pytest.raises(PermissionDenied):
        BookClubPoll.objects.execute_agent_change(
            actor_scope.book_club, actor_scope.user, _promise_vote(promise_poll, promise=True)
        )
    assert not CurrentBookPromise.objects.exists()


def test_inspect_says_when_a_promise_lets_you_vote(actor_scope, promise_poll):
    """Reading the polls tells the member they can vote by promising."""
    assert BookClubPoll.objects.inspect_for_agent(actor_scope.book_club, actor_scope.user)["can_vote_by_promising"]


def test_promise_field_only_applies_to_votes():
    """Sending a promise with any other operation is rejected."""
    with pytest.raises(CommandValidationError):
        PollCommand(operation="close", poll_id=uuid4(), promise_to_finish=True)
