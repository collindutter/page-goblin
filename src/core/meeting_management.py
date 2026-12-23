"""Reusable transactional meeting/proposal management on Meeting.objects."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from importlib import import_module
from typing import TYPE_CHECKING, cast
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers import serialize
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core import models
from core.meeting_commands import COMMAND_FIELDS
from core.notifications import NotificationType, notify_book_club

if TYPE_CHECKING:
    from datetime import time

    from django.forms import BaseForm

    from core.meeting_commands import MeetingCommand

_PAGE_SIZE = 20
# Operations any member may run for themselves; every other operation needs a meeting manager.
_MEMBER_OPERATIONS = ("set_availability", "set_rsvp")
_SLOT_PAGE_SIZE = 100
_MAX_OFFSET = 10000


@dataclass
class _Context:
    club: models.BookClub
    actor: models.User
    membership: models.BookClubMembership
    meeting: models.Meeting | None
    proposal: models.MeetingProposal | None
    data: dict[str, object]


class MeetingManagementMixin:
    """Club-scoped manager API shared by agent and future non-HTTP callers."""

    def _membership(self, book_club: models.BookClub, actor: models.User, *, lock: bool) -> models.BookClubMembership:
        users = models.User.objects.all()
        clubs = models.BookClub.objects.all()
        if lock:
            users, clubs = users.select_for_update(), clubs.select_for_update()
        current_club = clubs.filter(pk=book_club.pk).first()
        current_user = users.filter(pk=actor.pk).first()
        memberships = models.BookClubMembership.objects.select_related("role")
        if lock:
            memberships = memberships.select_for_update(of=("self",))
        membership = memberships.filter(user_id=actor.pk, book_club_id=book_club.pk).first()
        if current_user is None or not current_user.is_active or current_club is None or membership is None:
            message = "Active account and current club membership are required."
            raise PermissionDenied(message)
        membership.user, membership.book_club = current_user, current_club
        return membership

    def _resource(
        self,
        club: models.BookClub,
        identifier: UUID,
        *,
        proposal: bool,
        lock: bool,
    ) -> models.Meeting | models.MeetingProposal:
        if not isinstance(identifier, UUID):
            message = "Use a valid meeting or proposal UUID."
            raise ValidationError(message)
        query = models.MeetingProposal.objects.all() if proposal else models.Meeting.objects.all()
        if lock:
            query = query.select_for_update()
        resource = query.filter(pk=identifier, book_club_id=club.pk).first()
        if resource is None:
            message = "Meeting or proposal not found in your club. Inspect the club's IDs first."
            raise ValidationError(message)
        return resource

    def _zone(self, command: MeetingCommand) -> None:
        if command.timezone is None:
            return
        try:
            zone = ZoneInfo(command.timezone)
        except ZoneInfoNotFoundError, ValueError:
            message = "Use a valid IANA timezone, such as UTC or America/New_York."
            raise ValidationError(message) from None
        for instant in (command.meeting_at, command.closes_at):
            if instant is not None and instant.astimezone(zone).isoformat() != instant.isoformat():
                message = "The instant's local time/offset does not match the IANA zone. Correct invalid/DST times."
                raise ValidationError(message)

    def _proposal_zone(self, proposal: models.MeetingProposal) -> str:
        return proposal.timezone or settings.TIME_ZONE

    def _validate_calendar(self, dates: list[str], start: time, end: time, zone_name: str) -> None:
        try:
            zone = ZoneInfo(zone_name)
        except ZoneInfoNotFoundError, ValueError:
            message = "Proposal timezone is invalid. Ask a manager to correct it."
            raise ValidationError(message) from None
        for selected in dates:
            day = date.fromisoformat(selected)
            local = datetime.combine(day, start, tzinfo=zone)
            last = datetime.combine(day, end, tzinfo=zone)
            while local <= last:
                roundtrip = local.astimezone(UTC).astimezone(zone)
                if roundtrip != local or local.utcoffset() != local.replace(fold=1).utcoffset():
                    message = "Proposal range contains an ambiguous/nonexistent DST time. Choose a different range."
                    raise ValidationError(message)
                local += timedelta(minutes=15)

    def _clean(self, form: BaseForm) -> dict[str, object]:
        if not form.is_valid():
            raise ValidationError(dict(form.errors.items()))
        return form.cleaned_data

    def _meeting_data(self, club: models.BookClub, command: MeetingCommand) -> dict[str, object]:
        # Forms import models: resolve them only after the model registry has loaded.
        forms = import_module("core.forms")
        form_type = forms.MeetingEditForm if command.operation == "update_meeting" else forms.MeetingForm
        data = self._clean(
            form_type(
                club,
                data={
                    "book": command.book_id,
                    "meeting_at": command.meeting_at,
                    "meeting_location": command.meeting_location,
                },
            )
        )
        if command.operation == "finalize_proposal":
            selectable = club.get_available_books_for_override().filter(pk=command.book_id).exists()
            if not selectable and club.current_book_id != command.book_id:
                message = "Select a current book or a book from your club's poll/history choices."
                raise ValidationError(message)
        data["timezone"] = command.timezone
        return data

    def _proposal_data(self, context: _Context, command: MeetingCommand) -> dict[str, object]:
        proposal = context.proposal
        if proposal and proposal.status not in (
            models.MeetingProposal.Status.DRAFT,
            models.MeetingProposal.Status.OPEN,
        ):
            message = "Only draft or open proposals can be edited."
            raise ValidationError(message)
        forms = import_module("core.forms")
        form_type = forms.MeetingProposalEditForm if proposal else forms.MeetingProposalForm
        with timezone.override(command.timezone):
            data = self._clean(
                form_type(
                    book_club=context.club,
                    data={
                        "title": command.title,
                        "description": command.description,
                        "selected_dates": [value.isoformat() for value in command.selected_dates],
                        "time_start": command.time_start,
                        "time_end": command.time_end,
                        "closes_at": command.closes_at,
                    },
                )
            )
        self._validate_calendar(
            cast("list[str]", data["selected_dates"]),
            cast("time", data["time_start"]),
            cast("time", data["time_end"]),
            cast("str", command.timezone),
        )
        data["timezone"] = command.timezone
        if proposal:
            changed = any(getattr(proposal, key) != data[key] for key in ("time_start", "time_end"))
            changed = changed or sorted(set(proposal.selected_dates)) != data["selected_dates"]
            changed = changed or self._proposal_zone(proposal) != command.timezone
            if changed and proposal.availabilities.exists():
                message = "This proposal has responses. Keep its dates/time range/timezone or create a new proposal."
                raise ValidationError(message)
        return data

    def _validate_slots(self, proposal: models.MeetingProposal, slots: tuple[datetime, ...]) -> None:
        zone = self._proposal_zone(proposal)
        self._validate_calendar(proposal.selected_dates, proposal.time_start, proposal.time_end, zone)
        with timezone.override(zone):
            valid = set(proposal.get_time_slots())
        if not set(slots).issubset(valid):
            message = "Select exact slots from this proposal's availability grid."
            raise ValidationError(message)
        if any(slot <= timezone.now() for slot in slots):
            message = "Select future proposal slots."
            raise ValidationError(message)

    def _validate_member_answer(self, context: _Context, command: MeetingCommand) -> None:
        """Check a member's own availability or RSVP answer against the current proposal or meeting."""
        if context.proposal and command.operation == "set_availability":
            if not context.proposal.is_accepting_availability():
                message = "This proposal no longer accepts availability."
                raise ValidationError(message)
            self._validate_slots(context.proposal, command.slots)
        if context.meeting and command.operation == "set_rsvp" and context.meeting.is_past:
            message = "This meeting has already happened, so it no longer takes RSVPs."
            raise ValidationError(message)

    def _prepare(
        self,
        book_club: models.BookClub,
        actor: models.User,
        command: MeetingCommand,
        *,
        lock: bool = False,
    ) -> _Context:
        membership = self._membership(book_club, actor, lock=lock)
        club, actor = membership.book_club, membership.user
        role = membership.role
        can_manage = (
            role is not None
            and role.book_club_id == club.pk
            and (membership.is_admin or membership.is_manager)
            and membership.can_manage_meetings
        )
        if command.operation not in _MEMBER_OPERATIONS and not can_manage:
            message = "Your club role cannot manage meetings. Ask a club admin or manager."
            raise PermissionDenied(message)
        meeting = self._resource(club, command.meeting_id, proposal=False, lock=lock) if command.meeting_id else None
        proposal = self._resource(club, command.proposal_id, proposal=True, lock=lock) if command.proposal_id else None
        context = _Context(
            club,
            actor,
            membership,
            meeting if isinstance(meeting, models.Meeting) else None,
            proposal if isinstance(proposal, models.MeetingProposal) else None,
            {},
        )
        self._zone(command)
        if command.operation in ("create_meeting", "update_meeting", "finalize_proposal"):
            context.data = self._meeting_data(club, command)
        if command.operation in ("create_proposal", "update_proposal"):
            context.data = self._proposal_data(context, command)
        if command.operation in _MEMBER_OPERATIONS:
            self._validate_member_answer(context, command)
        if context.proposal and command.operation == "finalize_proposal":
            if context.proposal.status not in (
                models.MeetingProposal.Status.OPEN,
                models.MeetingProposal.Status.CLOSED,
            ):
                message = "Only open or closed proposals can be finalized."
                raise ValidationError(message)
            if models.Meeting.objects.filter(proposal=context.proposal).exists():
                message = "This proposal already has a meeting. Inspect or edit that meeting instead."
                raise ValidationError(message)
            if command.meeting_at is not None:
                self._validate_slots(context.proposal, (command.meeting_at,))
        return context

    def _proposal_consequences(self, proposal: models.MeetingProposal, command: MeetingCommand) -> str:
        zone = self._proposal_zone(proposal)
        legacy = " (legacy app timezone)" if not proposal.timezone else ""
        text = f" Proposal: {proposal.title} ({proposal.status}); {zone}{legacy}; "
        text += f"{proposal.availabilities.count()} response slots; creator {proposal.created_by_id}."
        if command.operation == "delete_proposal":
            text += f" Dates: {proposal.selected_dates}; {proposal.time_start}-{proposal.time_end}; "
            text += f"deadline: {proposal.closes_at.isoformat()}; description length: {len(proposal.description)}."
            text += " All availability is deleted; any scheduled meeting remains, detached from this proposal."
        if command.operation == "update_proposal":
            text += " Existing responses retained; schedule changes with responses are prohibited."
        return text

    def _summary(self, context: _Context, command: MeetingCommand) -> str:
        fields = command.model_dump(mode="json", exclude_none=True, include=COMMAND_FIELDS[command.operation])
        text = f"{command.operation.replace('_', ' ').capitalize()} in club {context.club.pk}. "
        text += "; ".join(f"{key.replace('_', ' ')}: {value}" for key, value in fields.items()) + "."
        if "book" in context.data:
            book = cast("models.Book", context.data["book"])
            text += f" Book: {book.title}."
        if context.meeting:
            meeting = context.meeting
            text += f" Existing: {meeting.book.title}, {meeting.meeting_at.isoformat()}, "
            text += f"{meeting.timezone}, {meeting.meeting_location}."
            if command.operation == "delete_meeting" and meeting.proposal_id:
                text += " Linked proposal remains scheduled."
        if context.proposal:
            text += self._proposal_consequences(context.proposal, command)
        if command.operation == "set_availability":
            text += " Only your own listed responses change."
        if command.operation == "set_rsvp":
            text += " Only your own RSVP changes; other members' answers are untouched."
        if command.operation in ("create_meeting", "update_meeting", "delete_meeting", "create_proposal"):
            text += " Notifies club members except you."
        elif command.operation == "finalize_proposal":
            text += " Creator remains in charge; notifies members except creator."
        return text

    def _fingerprint(self, context: _Context, command: MeetingCommand) -> str:
        club = context.club
        state = {
            "command": command.model_dump(mode="json"),
            "actor": [context.actor.pk, context.actor.is_active],
            "membership": [context.membership.pk, context.membership.role_id],
            "role": [context.membership.is_admin, context.membership.is_manager],
            "club": [club.pk, club.name, club.current_book_id],
            "books": list(club.get_all_books().order_by("pk").values("pk", "title")),
            "finalize_books": list(club.get_available_books_for_override().order_by("pk").values_list("pk", flat=True)),
            "max_dates": club.configuration.max_meeting_proposal_dates if club.get_configuration() else 30,
            "app_timezone": settings.TIME_ZONE,
        }
        if context.meeting:
            state["meeting"] = json.loads(serialize("json", [context.meeting]))
            state["rsvps"] = list(context.meeting.rsvps.order_by("user_id").values("user_id", "response"))
        if context.proposal:
            state["proposal"] = json.loads(serialize("json", [context.proposal]))
            state["availability"] = list(context.proposal.availabilities.order_by("user_id", "datetime").values())
            state["linked_meeting"] = list(models.Meeting.objects.filter(proposal=context.proposal).values())
        return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()

    def preview_agent_change(
        self,
        book_club: models.BookClub,
        actor: models.User,
        command: MeetingCommand,
    ) -> dict[str, str]:
        """Validate and describe without writes, status transitions or notifications."""
        context = self._prepare(book_club, actor, command)
        return {"summary": self._summary(context, command), "version": self._fingerprint(context, command)}

    def _notify(
        self, context: _Context, kind: NotificationType, payload: dict[str, object], excluded: models.User
    ) -> None:
        transaction.on_commit(partial(notify_book_club, context.club, kind, payload, exclude_users=[excluded]))

    def _save_meeting(self, context: _Context) -> models.Meeting:
        if context.meeting:
            for key, value in context.data.items():
                setattr(context.meeting, key, value)
            context.meeting.save(update_fields=list(context.data))
            kind = NotificationType.MEETING_EDITED
            meeting = context.meeting
        else:
            proposal = context.proposal
            meeting = models.Meeting.objects.create(
                book_club=context.club,
                in_charge_user=proposal.created_by if proposal else context.actor,
                proposal=proposal,
                **context.data,
            )
            if proposal:
                proposal.status = models.MeetingProposal.Status.SCHEDULED
                proposal.save(update_fields=["status", "updated_at"])
            meeting.log_scheduled(context.actor)
            kind = NotificationType.MEETING_SCHEDULED
        payload: dict[str, object] = {"meeting": meeting, "book_club": context.club}
        if context.proposal:
            payload["proposal"] = context.proposal
        self._notify(context, kind, payload, meeting.in_charge_user if context.proposal else context.actor)
        return meeting

    def _save_proposal(self, context: _Context) -> models.MeetingProposal:
        if context.proposal:
            for key, value in context.data.items():
                setattr(context.proposal, key, value)
            context.proposal.save(update_fields=[*context.data, "updated_at"])
            return context.proposal
        data = dict(context.data)
        zone = data.pop("timezone")
        proposal = models.MeetingProposal.objects.create_with_slots(
            book_club=context.club,
            created_by=context.actor,
            timezone_name=zone,
            **data,
        )
        self._notify(
            context,
            NotificationType.MEETING_PROPOSAL_OPEN,
            {"proposal": proposal, "book_club": context.club},
            context.actor,
        )
        return proposal

    def _delete_meeting(self, context: _Context, meeting: models.Meeting) -> None:
        payload = {
            "book_club": context.club,
            "book_title": meeting.book.title,
            "meeting_at": meeting.meeting_at,
            "meeting_timezone": meeting.timezone,
        }
        meeting.delete()
        self._notify(context, NotificationType.MEETING_DELETED, payload, context.actor)

    @transaction.atomic
    def execute_agent_change(
        self,
        book_club: models.BookClub,
        actor: models.User,
        command: MeetingCommand,
    ) -> dict[str, object]:
        """Revalidate under locks, execute atomically, and defer sends to the outer commit.

        Callers may add idempotency or interaction policy.
        """
        context = self._prepare(book_club, actor, command, lock=True)
        result: dict[str, object] = {"summary": self._summary(context, command)}
        if command.operation in ("create_meeting", "update_meeting", "finalize_proposal"):
            result["meeting_id"] = str(self._save_meeting(context).pk)
        elif command.operation in ("create_proposal", "update_proposal"):
            result["proposal_id"] = str(self._save_proposal(context).pk)
        elif command.operation == "delete_meeting" and context.meeting:
            result["meeting_id"] = str(context.meeting.pk)
            self._delete_meeting(context, context.meeting)
        elif command.operation == "delete_proposal" and context.proposal:
            result["proposal_id"] = str(context.proposal.pk)
            context.proposal.delete()
        elif command.operation == "set_availability" and context.proposal:
            for slot in command.slots:
                models.MeetingAvailability.objects.update_or_create(
                    proposal=context.proposal,
                    user=context.actor,
                    datetime=slot,
                    defaults={"availability_level": command.availability_level},
                )
            result.update(proposal_id=str(context.proposal.pk), slots_updated=len(command.slots))
        elif command.operation == "set_rsvp" and context.meeting and command.rsvp:
            rsvp = models.MeetingRSVP.objects.set_response(context.meeting, context.actor, command.rsvp)
            result.update(meeting_id=str(context.meeting.pk), your_rsvp=rsvp.response)
        return result

    def _place_rating(self, summary: models.MeetingPlaceSummary | None) -> dict[str, object] | None:
        """Place ratings for a past meeting: the actor's own stars and the club's average, if shared yet."""
        if summary is None:
            return None
        return {
            "your_rating": summary.your_rating,
            "club_average": summary.club_average,
            "club_rater_count": summary.club_rater_count,
        }

    def _rsvp_detail(self, meeting: models.Meeting, actor: models.User) -> dict[str, object]:
        """Everyone's answers by username, plus the actor's own, from prefetched RSVPs."""
        groups = meeting.rsvps_by_response()
        mine = meeting.rsvp_for(actor)
        return {
            "rsvps": {response: [rsvp.user.username for rsvp in rsvps] for response, rsvps in groups.items()},
            "your_rsvp": mine.response if mine else None,
            "accepting_rsvps": not meeting.is_past,
        }

    def _meeting_detail(
        self,
        meeting: models.Meeting,
        actor: models.User,
        place_summary: models.MeetingPlaceSummary | None = None,
    ) -> dict[str, object]:
        return {
            "meeting_id": str(meeting.pk),
            "book_id": str(meeting.book_id),
            "book_title": meeting.book.title,
            "meeting_at": meeting.meeting_at.isoformat(),
            "timezone": meeting.timezone,
            "meeting_location": meeting.meeting_location,
            "proposal_id": str(meeting.proposal_id) if meeting.proposal_id else None,
            "calendar_links": meeting.generate_calendar_links(),
            "ics_url": reverse(
                "meeting_ics_download", kwargs={"book_club_id": meeting.book_club_id, "meeting_id": meeting.pk}
            ),
            **self._rsvp_detail(meeting, actor),
            "place_rating": self._place_rating(place_summary),
        }

    def _proposal_detail(self, proposal: models.MeetingProposal, actor: models.User, offset: int) -> dict[str, object]:
        zone = self._proposal_zone(proposal)
        self._validate_calendar(proposal.selected_dates, proposal.time_start, proposal.time_end, zone)
        with timezone.override(zone):
            summary = proposal.get_availability_summary()
            own = proposal.get_user_availability(actor)
            best = proposal.get_best_time_slots(summary=summary)
        slots = list(summary)
        return {
            "proposal_id": str(proposal.pk),
            "title": proposal.title,
            "description": proposal.description,
            "status": proposal.status,
            "timezone": zone,
            "legacy_timezone": not bool(proposal.timezone),
            "selected_dates": proposal.selected_dates,
            "time_start": proposal.time_start.isoformat(),
            "time_end": proposal.time_end.isoformat(),
            "closes_at": proposal.closes_at.isoformat(),
            "accepting_availability": proposal.is_accepting_availability(),
            "slots": [
                {"slot": slot.isoformat(), **summary[slot], "your_level": own.get(slot)}
                for slot in slots[offset : offset + _SLOT_PAGE_SIZE]
            ],
            "slot_count": len(slots),
            "next_offset": offset + _SLOT_PAGE_SIZE if len(slots) > offset + _SLOT_PAGE_SIZE else None,
            "best_slots": [{"slot": slot.isoformat(), "score": score, **summary[slot]} for slot, score in best],
            "meeting_id": next(
                (str(pk) for pk in models.Meeting.objects.filter(proposal=proposal).values_list("pk", flat=True)), None
            ),
        }

    def _book_page(self, club: models.BookClub, offset: int) -> dict[str, object]:
        books = club.get_all_books().order_by("title", "pk")
        choices = list(books[offset : offset + _PAGE_SIZE])
        finalizable = set(
            club.get_available_books_for_override()
            .filter(pk__in=[book.pk for book in choices])
            .values_list("pk", flat=True)
        )
        return {
            "club_id": str(club.pk),
            "books": [
                {
                    "book_id": str(book.pk),
                    "title": book.title,
                    "can_finalize": book.pk in finalizable or book.pk == club.current_book_id,
                }
                for book in choices
            ],
            "books_next_offset": offset + _PAGE_SIZE if books.count() > offset + _PAGE_SIZE else None,
        }

    def inspect_for_agent(
        self,
        book_club: models.BookClub,
        actor: models.User,
        meeting_id: UUID | None = None,
        proposal_id: UUID | None = None,
        offset: int = 0,
    ) -> dict[str, object]:
        """Read-only paired lists (20 each), details, and slot grids (100 per page)."""
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= _MAX_OFFSET:
            message = "Offset must be an integer from 0 to 10000."
            raise ValidationError(message)
        if meeting_id is not None and proposal_id is not None:
            message = "Inspect a meeting or a proposal, not both."
            raise ValidationError(message)
        membership = self._membership(book_club, actor, lock=False)
        club, actor = membership.book_club, membership.user
        if meeting_id is not None:
            meeting = self._resource(club, meeting_id, proposal=False, lock=False)
            if isinstance(meeting, models.Meeting):
                summaries = models.MeetingPlaceRating.objects.summaries_for_meetings(club, actor, [meeting])
                return {
                    **self._book_page(club, offset),
                    **self._meeting_detail(meeting, actor, summaries.get(meeting.pk)),
                }
        if proposal_id is not None:
            proposal = self._resource(club, proposal_id, proposal=True, lock=False)
            if isinstance(proposal, models.MeetingProposal):
                return {**self._book_page(club, offset), **self._proposal_detail(proposal, actor, offset)}
        meetings = club.meetings.select_related("book").prefetch_related("rsvps__user").order_by("-meeting_at", "pk")
        proposals = club.meeting_proposals.order_by("-created_at", "pk")
        page = list(meetings[offset : offset + _PAGE_SIZE])
        summaries = models.MeetingPlaceRating.objects.summaries_for_meetings(club, actor, page)
        return {
            **self._book_page(club, offset),
            "offset": offset,
            "meetings": [self._meeting_detail(meeting, actor, summaries.get(meeting.pk)) for meeting in page],
            "proposals": [
                {
                    "proposal_id": str(proposal.pk),
                    "title": proposal.title,
                    "status": proposal.status,
                    "closes_at": proposal.closes_at.isoformat(),
                }
                for proposal in proposals[offset : offset + _PAGE_SIZE]
            ],
            "next_offset": offset + _PAGE_SIZE
            if max(meetings.count(), proposals.count()) > offset + _PAGE_SIZE
            else None,
        }
