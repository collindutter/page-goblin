"""Frozen, bounded requests for meeting/proposal management."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Operation = Literal[
    "create_meeting",
    "update_meeting",
    "delete_meeting",
    "create_proposal",
    "update_proposal",
    "delete_proposal",
    "set_availability",
    "finalize_proposal",
    "set_rsvp",
]
_MEETING_FIELDS = {"book_id", "meeting_at", "meeting_location", "timezone"}
_PROPOSAL_FIELDS = {"title", "description", "selected_dates", "time_start", "time_end", "closes_at", "timezone"}
COMMAND_FIELDS: dict[str, set[str]] = {
    "create_meeting": _MEETING_FIELDS,
    "update_meeting": _MEETING_FIELDS | {"meeting_id"},
    "delete_meeting": {"meeting_id"},
    "create_proposal": _PROPOSAL_FIELDS,
    "update_proposal": _PROPOSAL_FIELDS | {"proposal_id"},
    "delete_proposal": {"proposal_id"},
    "set_availability": {"proposal_id", "slots", "availability_level"},
    "finalize_proposal": _MEETING_FIELDS | {"proposal_id"},
    "set_rsvp": {"meeting_id", "rsvp"},
}
_OPTIONAL = {"description", "meeting_location"}


class MeetingCommand(BaseModel):
    """Frozen request. Updates replace every scheduling field; there is no implicit book/zone.

    Proposal dates use their persisted explicit IANA zone. Scheduling instants carry
    that zone's actual local offset, including DST. Availability updates only the
    actor's listed slots, leaving other responses unchanged. RSVPs set only the actor's
    own answer for an upcoming meeting.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    operation: Operation = Field(description="Requested meeting/proposal operation.")
    meeting_id: uuid.UUID | None = Field(default=None, description="Existing meeting in the authorized club.")
    proposal_id: uuid.UUID | None = Field(default=None, description="Existing proposal in the authorized club.")
    book_id: uuid.UUID | None = Field(default=None, description="Explicit selectable club book; never a global lookup.")
    meeting_at: AwareDatetime | None = Field(default=None, description="Offset-aware local meeting instant.")
    meeting_location: str = Field(
        default="", max_length=500, description="Replacement meeting location; blank allowed."
    )
    timezone: str | None = Field(default=None, max_length=50, description="Explicit persisted IANA scheduling zone.")
    title: str | None = Field(default=None, min_length=1, max_length=255, description="Replacement proposal title.")
    description: str = Field(default="", max_length=300, description="Replacement proposal description; blank allowed.")
    selected_dates: tuple[dt.date, ...] = Field(
        default=(), max_length=30, description="Calendar dates in the explicit zone."
    )
    time_start: dt.time | None = Field(default=None, description="Daily start, inclusive; no seconds or offset.")
    time_end: dt.time | None = Field(default=None, description="Daily end, exclusive; no seconds or offset.")
    closes_at: AwareDatetime | None = Field(
        default=None, description="Offset-aware local deadline in the explicit zone."
    )
    slots: tuple[AwareDatetime, ...] = Field(
        default=(), max_length=32, description="Exact proposal slots to update, max 32."
    )
    availability_level: Literal[0, 1] | None = Field(
        default=None, description="0 unavailable; 1 available, for actor only."
    )
    rsvp: Literal["going", "maybe", "not_going"] | None = Field(
        default=None, description="Your own answer for an upcoming meeting; replaces any earlier answer."
    )

    @model_validator(mode="after")
    def validate_operation(self) -> Self:
        """Reject irrelevant/missing fields and normalize immutable date/slot ordering."""
        allowed = COMMAND_FIELDS[self.operation]
        supplied = self.model_fields_set - {"operation"}
        if irrelevant := supplied - allowed:
            message = f"Fields not used by {self.operation}: {', '.join(sorted(irrelevant))}."
            raise ValueError(message)
        missing = {key for key in allowed - _OPTIONAL if getattr(self, key) in (None, ())}
        if missing:
            message = f"Provide {', '.join(sorted(missing))} for {self.operation}."
            raise ValueError(message)
        for value in (self.time_start, self.time_end):
            if value and (value.tzinfo is not None or value.second or value.microsecond or value.minute % 15):
                message = "Proposal times must be offset-free 15-minute boundaries."
                raise ValueError(message)
        object.__setattr__(self, "selected_dates", tuple(sorted(set(self.selected_dates))))
        object.__setattr__(self, "slots", tuple(sorted({value.astimezone(dt.UTC) for value in self.slots})))
        return self
