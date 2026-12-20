"""Sticker registry.

Stickers are small awards members collect over time. Each sticker type is defined
here in code and stored on ``UserSticker`` by its slug. The award rules live on
``UserStickerManager`` in ``core.models``.

First cut (#488): "first to rate" a club book, and club rating streaks.
"""

from __future__ import annotations

from dataclasses import dataclass

FIRST_RATING = "first_rating"
STREAK_TIERS: tuple[int, ...] = (5, 10, 25)


def streak_slug(tier: int) -> str:
    """Return the sticker slug for a streak tier (e.g. ``streak_5``)."""
    return f"streak_{tier}"


@dataclass(frozen=True)
class StickerDefinition:
    """Display data for one kind of sticker."""

    slug: str
    name: str
    description: str
    icon: str


_DEFINITIONS: tuple[StickerDefinition, ...] = (
    StickerDefinition(
        slug=FIRST_RATING,
        name="First to Rate",
        description="First in the club to rate a book",
        icon="fa-bolt",
    ),
    StickerDefinition(
        slug=streak_slug(5),
        name="5-Book Streak",
        description="Rated 5 club books in a row",
        icon="fa-fire",
    ),
    StickerDefinition(
        slug=streak_slug(10),
        name="10-Book Streak",
        description="Rated 10 club books in a row",
        icon="fa-fire-flame-curved",
    ),
    StickerDefinition(
        slug=streak_slug(25),
        name="25-Book Streak",
        description="Rated 25 club books in a row",
        icon="fa-crown",
    ),
)

STICKERS: dict[str, StickerDefinition] = {definition.slug: definition for definition in _DEFINITIONS}

STICKER_CHOICES: list[tuple[str, str]] = [(definition.slug, definition.name) for definition in _DEFINITIONS]


def get_sticker(slug: str) -> StickerDefinition:
    """Return the definition for a sticker slug.

    Raises:
        KeyError: If the slug is not a known sticker.
    """
    return STICKERS[slug]
