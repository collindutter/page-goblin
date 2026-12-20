"""Immutable, bounded poll inputs; Django form and business rules remain on the manager."""

import uuid
from typing import ClassVar, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

PollUUID = uuid.UUID


class PollBook(BaseModel):
    """New, option-local book metadata; existing global book IDs are not accepted."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=500, description="Book title")
    author: str = Field(min_length=1, max_length=255, description="Book author")
    url: str = Field(default="", max_length=500, description="Optional book URL, validated by the nomination form")
    # Matches core.models.SUGGESTION_NOTE_MAX_LENGTH (not imported here: models imports this module)
    note: str | None = Field(
        default=None,
        max_length=280,
        description=(
            "Optional note on why the book was suggested, shown to voters. Only for clubs that allow "
            "suggestion notes. On edit_option, leave it out to keep the current note, or send an empty "
            "string to clear it"
        ),
    )


class PollCommand(BaseModel):
    """An immutable request; update replaces all draft settings, and ballots list options in rank order."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    operation: Literal[
        "create",
        "update",
        "duplicate",
        "add_option",
        "edit_option",
        "remove_option",
        "select_suggesters",
        "random_suggesters",
        "open",
        "close",
        "cancel",
        "finalize",
        "vote",
    ]
    poll_id: PollUUID | None = Field(default=None, description="Poll in the contact's fixed club; absent for create")
    title: str | None = Field(default=None, max_length=255, description="Full poll title; blank is allowed")
    voting_type: Literal["standard", "ranked_choice"] | None = Field(default=None, description="Election method")
    poll_opens_at: AwareDatetime | None = Field(default=None, description="Offset-aware suggestion deadline")
    poll_closes_at: AwareDatetime | None = Field(default=None, description="Offset-aware voting deadline")
    timezone: str | None = Field(default=None, max_length=100, description="Explicit IANA zone for supplied instants")
    books: tuple[PollBook, ...] = Field(default=(), max_length=5, description="Optional initial nominations for create")
    book: PollBook | None = Field(default=None, description="Complete replacement metadata for add/edit option")
    option_id: PollUUID | None = Field(default=None, description="Option in the specified poll for edit/remove")
    member_ids: tuple[int, ...] = Field(default=(), max_length=20, description="Eligible user IDs for manual selection")
    ballot: tuple[PollUUID, ...] = Field(
        default=(),
        max_length=20,
        description="Own ballot: one standard option or every RCV option",
    )
    promise_to_finish: bool = Field(
        default=False,
        description=(
            "Vote only: promise to finish the club's current book. Needed when the club asks members to rate it"
            " before voting and you haven't yet; the club sees that your vote rests on the promise"
        ),
    )

    _required: ClassVar[dict[str, set[str]]] = {
        "create": {"title", "voting_type", "poll_opens_at", "poll_closes_at", "timezone"},
        "update": {"poll_id", "title", "voting_type", "poll_opens_at", "poll_closes_at", "timezone"},
        "duplicate": {"poll_id", "title", "poll_opens_at", "poll_closes_at", "timezone"},
        "add_option": {"poll_id", "book"},
        "edit_option": {"poll_id", "option_id", "book"},
        "remove_option": {"poll_id", "option_id"},
        "select_suggesters": {"poll_id", "member_ids"},
        "vote": {"poll_id", "ballot"},
    }

    @model_validator(mode="after")
    def validate_operation_fields(self) -> Self:
        """Reject irrelevant fields, missing data, duplicate IDs and invalid local offsets."""
        required = self._required.get(self.operation, {"poll_id"})
        allowed = (
            required
            | {"operation"}
            | ({"books"} if self.operation == "create" else set())
            | ({"promise_to_finish"} if self.operation == "vote" else set())
        )
        if self.model_fields_set - allowed:
            msg = "Remove fields that do not apply to this operation."
            raise ValueError(msg)
        if any(getattr(self, name) is None or name not in self.model_fields_set for name in required):
            msg = f"Required fields: {', '.join(sorted(required))}."
            raise ValueError(msg)
        if (self.operation == "select_suggesters" and not self.member_ids) or (
            self.operation == "vote" and not self.ballot
        ):
            msg = "Select at least one member or ballot option."
            raise ValueError(msg)
        for ids in (self.member_ids, self.ballot):
            if len(ids) != len(set(ids)):
                msg = "IDs must not repeat."
                raise ValueError(msg)
        if any(member_id <= 0 for member_id in self.member_ids):
            msg = "Member IDs must be positive."
            raise ValueError(msg)
        self._validate_zone()
        return self

    def _validate_zone(self) -> None:
        if self.timezone is None:
            return
        try:
            zone = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            msg = "Use a valid IANA timezone."
            raise ValueError(msg) from exc
        for instant in (self.poll_opens_at, self.poll_closes_at):
            if instant is not None:
                local = instant.astimezone(zone)
                if (
                    local.replace(tzinfo=None) != instant.replace(tzinfo=None)
                    or local.utcoffset() != instant.utcoffset()
                ):
                    msg = "The instant's local time and offset must match its IANA zone (check DST)."
                    raise ValueError(msg)
