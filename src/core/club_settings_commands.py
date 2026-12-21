"""Frozen, bounded requests to change a club's settings, bylaws included."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

VotingPermission = Literal["free", "read_last_book", "read_x_of_y", "current_and_x_of_y"]
SuggesterPermission = Literal["free", "read_last_book", "read_x_of_y", "current_and_x_of_y"]
PollSuggesters = Literal["admin_controlled", "one_per_member", "pick_x"]
RatingScale = Literal["five_star", "ten_point"]


class ClubSettingsCommand(BaseModel):
    """Change some of a club's settings. Only the fields given change; the rest keep their saved values.

    The same rules as the club's settings page apply: for example, the X and Y counts are only kept for the
    "x_of_y" permission types, and X can't be more than Y.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=255, description="The club's name.")
    bylaws: str | None = Field(
        default=None,
        max_length=10_000,
        description="The club's bylaws as Markdown, replacing the old text. An empty string removes them.",
    )
    voting_permission_type: VotingPermission | None = Field(default=None, description="Who may vote in polls.")
    voting_permission_x: int | None = Field(
        default=None, ge=1, description="For the x_of_y voting types: books the voter must have rated."
    )
    voting_permission_y: int | None = Field(
        default=None, ge=1, description="For the x_of_y voting types: out of this many recent club books."
    )
    poll_suggestor_type: PollSuggesters | None = Field(default=None, description="Who adds books to polls.")
    poll_suggestor_x: int | None = Field(
        default=None, ge=1, description="For pick_x: how many members are picked to suggest."
    )
    restrict_voting_bad_standing: bool | None = Field(default=None, description="Members in bad standing can't vote.")
    restrict_suggesting_bad_standing: bool | None = Field(
        default=None, description="Members in bad standing can't suggest books."
    )
    allow_suggestion_notes: bool | None = Field(
        default=None, description="Suggesters can add a short note on why they picked a book."
    )
    suggestor_permission_type: SuggesterPermission | None = Field(
        default=None, description="Reading required before a member may suggest books."
    )
    suggestor_permission_x: int | None = Field(
        default=None, ge=1, description="For the x_of_y suggester types: books the member must have rated."
    )
    suggestor_permission_y: int | None = Field(
        default=None, ge=1, description="For the x_of_y suggester types: out of this many recent club books."
    )
    rotation_enabled: bool | None = Field(default=None, description="Track an in/out member rotation.")
    rating_scale_type: RatingScale | None = Field(default=None, description="The club's rating scale.")
    show_ratings_before_closed: bool | None = Field(
        default=None, description="Members see others' ratings right after rating, before the book closes."
    )

    @model_validator(mode="after")
    def _changes_something(self) -> Self:
        if not self.model_fields_set:
            message = "Give at least one setting to change."
            raise ValueError(message)
        return self
