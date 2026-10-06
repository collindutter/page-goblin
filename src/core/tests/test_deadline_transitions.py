"""Shared deadline entrypoints, web regressions, catch-up transitions and transaction boundaries."""

from datetime import timedelta
from io import StringIO
from unittest.mock import Mock

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.meeting_commands import MeetingCommand
from core.models import BookClubPoll, BookClubPollVote, Meeting, MeetingAvailability, MeetingProposal
from core.notifications import NotificationType
from core.notifications.models import SentReminderRecord
from core.tasks.polls import process_polls_task
from core.tasks.proposals import process_proposals_task

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def delivery(monkeypatch):
    """Replace external delivery, leaving transition code and ORM real."""
    sink = Mock()
    monkeypatch.setattr("core.models.notify_book_club", sink)
    return sink


@pytest.mark.parametrize("status", ["draft", "active", "closed", "cancelled"])
def test_poll_effective_exact_boundary(poll, poll_option, status):
    """At the exact closing instant no state accepts votes or suggestions."""
    poll.status = status
    poll.save(update_fields=["status"])
    expected = "cancelled" if status == "cancelled" else "closed"
    assert poll.effective_status(poll.poll_closes_at) == expected
    assert poll.effective_status(poll.poll_closes_at + timedelta(microseconds=1)) == expected
    if status in ("draft", "active"):
        assert poll.effective_status(poll.poll_closes_at - timedelta(microseconds=1)) == "active"


def test_empty_lagged_poll_effective_cancelled(poll):
    """A draft with no options and both deadlines elapsed projects cancellation, never an election."""
    assert poll.effective_status(poll.poll_closes_at) == "cancelled"


@pytest.mark.parametrize("status", ["draft", "open", "closed", "scheduled", "cancelled"])
def test_proposal_effective_exact_boundary(meeting_proposal, status):
    """Draft/open expiration is closed exactly at the deadline; terminal states remain terminal."""
    meeting_proposal.status = status
    expected = "closed" if status in ("draft", "open") else status
    assert meeting_proposal.effective_status(meeting_proposal.closes_at) == expected
    assert meeting_proposal.effective_status(meeting_proposal.closes_at - timedelta(microseconds=1)) == status


@pytest.mark.parametrize("path", ["queryset", "command", "task"])
def test_lagged_poll_catchup_closes_without_false_open(
    poll, poll_option, path, delivery, django_capture_on_commit_callbacks
):
    """All scheduler entrypoints close overdue populated drafts once and defer notification."""
    BookClubPoll.objects.filter(pk=poll.pk).update(
        status="draft",
        poll_opens_at=timezone.now() - timedelta(days=2),
        poll_closes_at=timezone.now() - timedelta(days=1),
    )
    with django_capture_on_commit_callbacks(execute=True):
        for _ in range(2):
            if path == "queryset":
                BookClubPoll.objects.all().process_status_transitions()
            elif path == "command":
                call_command("process_polls", stdout=StringIO())
            else:
                process_polls_task()
        delivery.assert_not_called()
    poll.refresh_from_db()
    assert poll.status == "closed"
    delivery.assert_called_once()
    assert delivery.call_args.args[1] == NotificationType.POLL_RESULTS_AVAILABLE
    assert SentReminderRecord.objects.filter(notification_type="poll_closed").count() == 1
    assert not SentReminderRecord.objects.filter(notification_type="poll_opened").exists()


@pytest.mark.parametrize("path", ["queryset", "command", "task"])
@pytest.mark.parametrize("status", ["draft", "open"])
def test_lagged_proposal_catchup_is_shared_and_deduped(
    meeting_proposal, path, status, delivery, django_capture_on_commit_callbacks
):
    """An expired pending proposal closes exactly once through every processing path."""
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(status=status, closes_at=timezone.now())
    with django_capture_on_commit_callbacks(execute=True):
        for _ in range(2):
            if path == "queryset":
                MeetingProposal.objects.all().process_status_transitions()
            elif path == "command":
                call_command("process_proposals", stdout=StringIO())
            else:
                process_proposals_task()
        delivery.assert_not_called()
    meeting_proposal.refresh_from_db()
    assert meeting_proposal.status == "closed"
    delivery.assert_called_once()
    assert delivery.call_args.args[1] == NotificationType.MEETING_PROPOSAL_CLOSED
    assert SentReminderRecord.objects.filter(notification_type="proposal_closed").count() == 1


@pytest.mark.parametrize("resource", ["poll", "proposal"])
def test_transition_rollback_and_retry(
    poll, poll_option, meeting_proposal, resource, delivery, django_capture_on_commit_callbacks
):
    """Rollback restores state and dedupe receipts; retry still sends only after commit."""
    now = timezone.now()
    BookClubPoll.objects.filter(pk=poll.pk).update(poll_closes_at=now)
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(closes_at=now)
    instance = poll if resource == "poll" else meeting_proposal
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(RuntimeError), transaction.atomic():
        instance.process_status_transition(now)
        message = "rollback transition"
        raise RuntimeError(message)
    instance.refresh_from_db()
    assert instance.status == ("draft" if resource == "poll" else "open")
    assert not SentReminderRecord.objects.exists()
    delivery.assert_not_called()
    with django_capture_on_commit_callbacks(execute=True):
        assert instance.process_status_transition(now)
        delivery.assert_not_called()
    delivery.assert_called_once()


def test_poll_opens_then_closes_once(poll, poll_option, delivery, django_capture_on_commit_callbacks):
    """Rechecking stale instances under locks cannot re-open or duplicate a notification."""
    now = timezone.now()
    BookClubPoll.objects.filter(pk=poll.pk).update(poll_opens_at=now)
    stale = BookClubPoll.objects.get(pk=poll.pk)
    with django_capture_on_commit_callbacks(execute=True):
        assert poll.process_status_transition(now) == "active"
        assert stale.process_status_transition(now) is None
    assert delivery.call_count == 1
    with django_capture_on_commit_callbacks(execute=True):
        assert poll.process_status_transition(poll.poll_closes_at) == "closed"
        assert stale.process_status_transition(poll.poll_closes_at) is None
    assert delivery.call_count == 2
    assert SentReminderRecord.objects.count() == 2


def test_scheduler_dry_run_does_not_write(poll, poll_option, meeting_proposal, delivery):
    """Both dry-run commands predict lagged closure without notifications/receipts."""
    BookClubPoll.objects.filter(pk=poll.pk).update(poll_closes_at=timezone.now())
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(status="draft", closes_at=timezone.now())
    for name in ("process_polls", "process_proposals"):
        out = StringIO()
        call_command(name, dry_run=True, stdout=out)
        assert "1 closed" in out.getvalue()
    poll.refresh_from_db()
    meeting_proposal.refresh_from_db()
    assert poll.status == meeting_proposal.status == "draft"
    assert not SentReminderRecord.objects.exists()
    delivery.assert_not_called()


def test_effective_domain_inspection_only_selects(user, book_club, poll, poll_option, meeting_proposal, delivery):
    """All domain projections used by MCP execute SELECTs only, not lazy transitions."""
    BookClubPoll.objects.filter(pk=poll.pk).update(poll_closes_at=timezone.now())
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(status="draft", closes_at=timezone.now())
    with CaptureQueriesContext(connection) as captured:
        assert BookClubPoll.objects.inspect_for_agent(book_club, user)["polls"][0]["status"] == "closed"
        assert Meeting.objects.inspect_for_agent(book_club, user, proposal_id=meeting_proposal.pk)["status"] == "closed"
        assert book_club.get_management_context(user)["polls"][0]["status"] == "closed"
    assert captured.captured_queries
    assert all(query["sql"].lstrip().startswith("SELECT") for query in captured.captured_queries)
    delivery.assert_not_called()


def test_vote_manager_reloads_stale_expired_poll(poll, poll_option, user):
    """A cached active instance cannot replace an existing vote after expiry."""
    BookClubPoll.objects.filter(pk=poll.pk).update(status="active")
    vote = BookClubPollVote.objects.create_vote(poll, user, {poll_option.pk: 1})
    BookClubPoll.objects.filter(pk=poll.pk).update(poll_closes_at=timezone.now())
    with pytest.raises(ValueError, match="closed"):
        BookClubPollVote.objects.create_vote(poll, user, {poll_option.pk: 1})
    assert BookClubPollVote.objects.get().pk == vote.pk


@pytest.mark.parametrize("status", ["draft", "active"])
def test_web_vote_rejects_expired_poll(client, user, book_club, poll, poll_option, status):
    """The web POST shares the effective guard even when both deadlines elapsed in draft."""
    client.force_login(user)
    BookClubPoll.objects.filter(pk=poll.pk).update(status=status, poll_closes_at=timezone.now())
    response = client.post(reverse("poll_vote", args=[book_club.pk, poll.pk]), {"option": str(poll_option.pk)})
    assert response.status_code == 302
    assert not BookClubPollVote.objects.exists()


def test_web_availability_rejects_expired_proposal(client, user, book_club, meeting_proposal):
    """Lagged persisted OPEN cannot accept a web availability request."""
    client.force_login(user)
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(closes_at=timezone.now())
    response = client.post(
        reverse("meeting_proposal_availability_update", args=[book_club.pk, meeting_proposal.pk]),
        {"datetime": "2040-06-10T19:00:00+00:00"},
    )
    assert response.status_code == 400
    assert not MeetingAvailability.objects.exists()


def test_availability_domain_reloads_stale_proposal(meeting_proposal, user):
    """The write entrypoint rechecks persisted expiry, not its stale caller's OPEN state."""
    slot = meeting_proposal.get_time_slots()[-1]
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(closes_at=timezone.now())
    with pytest.raises(ValidationError, match="no longer accepts"):
        meeting_proposal.set_availability(user, [slot], 1)
    assert not MeetingAvailability.objects.exists()


def test_partial_meeting_save_does_not_resubmit_omitted_fields(user, book_club, meeting):
    """Combined form validation can retain fields, but SQL UPDATE must include only the edit."""
    command = MeetingCommand(operation="update_meeting", meeting_id=meeting.pk, meeting_location="")
    with CaptureQueriesContext(connection) as captured:
        Meeting.objects.execute_agent_change(book_club, user, command)
    updates = [query["sql"] for query in captured.captured_queries if query["sql"].startswith('UPDATE "core_meeting"')]
    assert len(updates) == 1
    assert '"meeting_location" =' in updates[0]
    for omitted in ("book_id", "meeting_at", "timezone", "in_charge_user_id", "proposal_id"):
        assert f'"{omitted}" =' not in updates[0]


@pytest.mark.parametrize("resource", ["poll", "proposal", "reminder"])
def test_real_transition_receipt_failure_rolls_back(
    poll, poll_option, meeting_proposal, resource, delivery, django_capture_on_commit_callbacks, monkeypatch
):
    """Unexpected reminder-receipt failures propagate, roll back state and never send."""
    notify = Mock()
    monkeypatch.setattr("core.models.notify_user", notify)
    now = timezone.now()
    BookClubPoll.objects.filter(pk=poll.pk).update(
        status="active",
        poll_closes_at=now + timedelta(minutes=30) if resource == "reminder" else now,
    )
    MeetingProposal.objects.filter(pk=meeting_proposal.pk).update(closes_at=now)
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE TRIGGER transition_receipt_failure BEFORE INSERT ON core_sentreminderrecord "
            "BEGIN SELECT RAISE(ABORT, 'transition receipt failure'); END"
        )
    instance = meeting_proposal if resource == "proposal" else poll
    try:
        with django_capture_on_commit_callbacks(execute=True), pytest.raises(IntegrityError):
            if resource == "reminder":
                instance.schedule_closing_reminders(timedelta(hours=1))
            else:
                instance.process_status_transition(now)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TRIGGER transition_receipt_failure")
    instance.refresh_from_db()
    assert instance.status == ("open" if resource == "proposal" else "active")
    assert not SentReminderRecord.objects.exists()
    delivery.assert_not_called()
    notify.assert_not_called()
    with django_capture_on_commit_callbacks(execute=True):
        if resource == "reminder":
            instance.schedule_closing_reminders(timedelta(hours=1))
        else:
            instance.process_status_transition(now)
    assert SentReminderRecord.objects.count() == 1
    assert (notify if resource == "reminder" else delivery).call_count == 1


def test_closing_reminder_stale_candidate_rechecks_extension(poll, poll_option, monkeypatch):
    """A candidate loaded before extension cannot reserve or send an obsolete schedule reminder."""
    notify = Mock()
    monkeypatch.setattr("core.models.notify_user", notify)
    BookClubPoll.objects.filter(pk=poll.pk).update(
        status="active", poll_closes_at=timezone.now() + timedelta(minutes=30)
    )
    stale = BookClubPoll.objects.get(pk=poll.pk)
    BookClubPoll.objects.filter(pk=poll.pk).update(poll_closes_at=timezone.now() + timedelta(days=1))
    assert stale.schedule_closing_reminders(timedelta(hours=1)) == []
    assert not SentReminderRecord.objects.exists()
    notify.assert_not_called()


def test_closing_reminder_command_defers_and_dedupes(
    poll, poll_option, monkeypatch, django_capture_on_commit_callbacks
):
    """Command scheduling is atomic and repeated processing cannot duplicate reserved sends."""
    notify = Mock()
    monkeypatch.setattr("core.models.notify_user", notify)
    BookClubPoll.objects.filter(pk=poll.pk).update(
        status="active", poll_closes_at=timezone.now() + timedelta(minutes=30)
    )
    with django_capture_on_commit_callbacks(execute=True):
        call_command("process_reminders", stdout=StringIO())
        call_command("process_reminders", stdout=StringIO())
        notify.assert_not_called()
    notify.assert_called_once()
    assert SentReminderRecord.objects.count() == 1
    assert notify.call_args.args[1] == NotificationType.POLL_CLOSING_SOON


@pytest.mark.parametrize("resource", ["poll", "suggestions", "proposal", "meeting"])
def test_time_change_signals_defer_and_discard_rollback(
    poll, poll_option, meeting_proposal, meeting, resource, monkeypatch, django_capture_on_commit_callbacks
):
    """Time-change signals cannot emit any notification from a rolled-back save."""
    notify = Mock()
    monkeypatch.setattr("core.models.notify_user", notify)
    monkeypatch.setattr("core.signals.notify_user", notify)
    instance = {"poll": poll, "suggestions": poll, "proposal": meeting_proposal, "meeting": meeting}[resource]
    field = {
        "poll": "poll_closes_at",
        "suggestions": "poll_opens_at",
        "proposal": "closes_at",
        "meeting": "meeting_at",
    }[resource]
    if resource == "poll":
        BookClubPoll.objects.filter(pk=poll.pk).update(status="active")
        instance.refresh_from_db()
    original = getattr(instance, field)
    message = "rollback time change"
    with django_capture_on_commit_callbacks(execute=True), pytest.raises(RuntimeError), transaction.atomic():
        setattr(instance, field, timezone.now() + timedelta(minutes=30))
        instance.save(update_fields=[field])
        notify.assert_not_called()
        raise RuntimeError(message)
    instance.refresh_from_db()
    assert getattr(instance, field) == original
    assert not SentReminderRecord.objects.exists()
    notify.assert_not_called()


@pytest.mark.django_db(transaction=True)
def test_closing_reminder_delivery_failure_does_not_skip_later_recipients(
    poll, user, other_user, other_membership, monkeypatch, caplog
):
    """A real commit reserves both receipts and attempts both sends despite the first failure."""
    BookClubPoll.objects.filter(pk=poll.pk).update(
        status="active", poll_closes_at=timezone.now() + timedelta(minutes=30)
    )
    attempted = []

    def deliver(member, kind, context) -> None:
        assert not connection.in_atomic_block
        assert SentReminderRecord.objects.filter(notification_type="poll_closing_soon").count() == 2
        attempted.append(member.pk)
        if len(attempted) == 1:
            message = "first reminder delivery failed"
            raise RuntimeError(message)

    notify = Mock(side_effect=deliver)
    monkeypatch.setattr("core.models.notify_user", notify)
    scheduled = poll.schedule_closing_reminders(timedelta(hours=1))
    assert {member.pk for member in scheduled} == {user.pk, other_user.pk}
    assert attempted == [member.pk for member in scheduled]
    assert notify.call_count == 2
    assert "first reminder delivery failed" in caplog.text
    assert "Error calling" in caplog.text
    assert set(SentReminderRecord.objects.values_list("user_id", flat=True)) == {user.pk, other_user.pk}
    assert poll.schedule_closing_reminders(timedelta(hours=1)) == []
    assert notify.call_count == 2


def test_web_availability_deadline_race_returns_400_without_writes(
    client, user, book_club, meeting_proposal, monkeypatch
):
    """Advance the clock after the view guard but before the real lock-time deadline check."""
    slot = meeting_proposal.get_time_slots()[0]
    existing = MeetingAvailability.objects.create(proposal=meeting_proposal, user=user, datetime=slot)
    client.force_login(user)
    # Keep unrelated session-activity middleware from writing during the captured request.
    session = client.session
    session["_last_active_updated"] = meeting_proposal.closes_at.isoformat()
    session.save()
    now = meeting_proposal.closes_at - timedelta(microseconds=1)
    monkeypatch.setattr(timezone, "now", lambda: now)
    advanced = False

    def cross_deadline(execute, sql, params, many, context) -> object:
        nonlocal now, advanced
        # This first-cell lookup occurs only after the view accepted the initial deadline.
        if sql.startswith("SELECT") and 'FROM "core_meetingavailability"' in sql:
            now = meeting_proposal.closes_at
            advanced = True
        return execute(sql, params, many, context)

    with CaptureQueriesContext(connection) as captured, connection.execute_wrapper(cross_deadline):
        response = client.post(
            reverse("meeting_proposal_availability_update", args=[book_club.pk, meeting_proposal.pk]),
            {"datetimes": [slot.isoformat()]},
            content_type="application/json",
            headers={"Datastar-Request": "true"},
        )
    assert advanced
    assert response.status_code == 400
    assert "no longer accepts availability" in response.json()["error"]
    proposal_reads = [query for query in captured.captured_queries if 'FROM "core_meetingproposal"' in query["sql"]]
    assert len(proposal_reads) == 2  # Initial view load and the shared domain's lock-time reload.
    assert not any(query["sql"].startswith(("INSERT", "UPDATE", "DELETE")) for query in captured.captured_queries)
    assert list(MeetingAvailability.objects.values_list("pk", "availability_level")) == [(existing.pk, 0)]


@pytest.mark.parametrize("slot_count", [4, 20])
def test_web_availability_batches_mixed_existing_and_new_actor_slots(
    client, user, other_user, other_membership, book_club, meeting_proposal, slot_count
):
    """A realistic multi-slot set uses constant availability queries and deduplicates both kinds."""
    all_slots = meeting_proposal.get_time_slots()
    selected = all_slots[:slot_count]
    untouched = all_slots[-1]
    MeetingAvailability.objects.bulk_create(
        [MeetingAvailability(proposal=meeting_proposal, user=user, datetime=slot) for slot in selected[::2]]
        + [MeetingAvailability(proposal=meeting_proposal, user=user, datetime=untouched)]
        + [MeetingAvailability(proposal=meeting_proposal, user=other_user, datetime=slot) for slot in selected]
    )
    client.force_login(user)
    with CaptureQueriesContext(connection) as captured:
        response = client.post(
            reverse("meeting_proposal_availability_update", args=[book_club.pk, meeting_proposal.pk]),
            {"datetimes": [slot.isoformat() for slot in [*selected, selected[0], selected[-1]]]},
            content_type="application/json",
            headers={"Datastar-Request": "true"},
        )
    assert response.status_code == 200
    availability_sql = [
        query["sql"] for query in captured.captured_queries if '"core_meetingavailability"' in query["sql"]
    ]
    assert len(availability_sql) == 6  # First cell, bulk fetch, one update/insert, and two grid reads.
    assert sum(sql.startswith("UPDATE") for sql in availability_sql) == 1
    assert sum(sql.startswith("INSERT") for sql in availability_sql) == 1
    actor_records = MeetingAvailability.objects.filter(proposal=meeting_proposal, user=user)
    assert actor_records.count() == slot_count + 1
    assert actor_records.filter(datetime__in=selected, availability_level=1).count() == slot_count
    assert actor_records.get(datetime=untouched).availability_level == 0
    assert (
        MeetingAvailability.objects.filter(proposal=meeting_proposal, user=other_user, availability_level=0).count()
        == slot_count
    )
