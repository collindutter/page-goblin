"""Shareable PageGoblin Wrapped pictures (#557).

Draws story-sized PNGs (1080x1920, the size Instagram and Messages stories use) from a
club's recap, server-side with Pillow and the app's own fonts, so the picture looks the
same on every phone and needs nothing from the browser. Two cards:

- ``club``: the club's year (books, pages, favorite book, most divisive book).
- ``you``: the viewer's own year in the club (books, pages, average, critic title, favorite).

The pictures leave out other members' names: they're made to be posted outside the club.
"""

from __future__ import annotations

import io
from functools import lru_cache
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.humanize.templatetags.humanize import intcomma
from PIL import Image, ImageDraw, ImageFilter, ImageFont

if TYPE_CHECKING:
    from core.services.wrapped import ClubWrapped, WrappedBook

WIDTH = 1080
HEIGHT = 1920
MARGIN = 96
# Instagram and Messages draw over roughly the top and bottom 250px of a story, so the
# content stays between these lines.
SAFE_TOP = 250
SAFE_BOTTOM = HEIGHT - 250
CONTENT_WIDTH = WIDTH - 2 * MARGIN

JADE = (67, 170, 139)
CORAL = (255, 111, 89)
CREAM = (255, 245, 208)
INK = (11, 13, 12)
BLACK = (0, 0, 0)
GOLD = (246, 196, 83)

CARD_KINDS = ("club", "you")
# A long number in a stat tile shrinks to fit, down to this size.
MIN_TILE_VALUE_SIZE = 48

# Weight and optical size for the variable fonts (see static/fonts/OFL-*.txt).
SERIF_BLACK = 900
SERIF_BOLD = 700
SANS_BOLD = 700
SANS_MEDIUM = 500
SERIF_OPTICAL_SIZE = 144


@lru_cache(maxsize=32)
def _font(family: str, size: int, weight: int) -> ImageFont.FreeTypeFont:
    """Load one of the app's variable fonts at a size and weight."""
    path = settings.BASE_DIR / "static" / "fonts" / f"{family}-latin.woff2"
    font = ImageFont.truetype(str(path), size)
    axes = {axis["name"]: axis for axis in font.get_variation_axes()}
    values = []
    for name, axis in axes.items():
        if name == b"Weight":
            values.append(weight)
        elif name == b"Optical Size":
            values.append(min(SERIF_OPTICAL_SIZE, axis["maximum"] or SERIF_OPTICAL_SIZE))
        else:
            values.append(axis["default"])
    font.set_variation_by_axes(values)
    return font


def serif(size: int, weight: int = SERIF_BLACK) -> ImageFont.FreeTypeFont:
    """Fraunces, the headline face."""
    return _font("fraunces", size, weight)


def sans(size: int, weight: int = SANS_BOLD) -> ImageFont.FreeTypeFont:
    """DM Sans, the body face."""
    return _font("dm-sans", size, weight)


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int) -> list[str]:
    """Break text into lines that fit, ending with an ellipsis if it runs out of lines."""
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if font.getlength(candidate) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
        # A single word wider than the line gets cut to fit
        while font.getlength(current) > max_width and len(current) > 1:
            current = current[:-1]
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and font.getlength(f"{last}…") > max_width:
            last = last[:-1].rstrip()
        lines[-1] = f"{last}…"
    return lines


class Card:
    """A story-sized canvas with a cursor that moves down as things are drawn."""

    def __init__(self, background: tuple[int, int, int], *, blobs: bool) -> None:
        """Start a card with a solid background and, optionally, blurred color blobs."""
        self.image = Image.new("RGB", (WIDTH, HEIGHT), background)
        if blobs:
            glow = Image.new("RGB", (WIDTH, HEIGHT), background)
            glow_draw = ImageDraw.Draw(glow)
            glow_draw.ellipse((-420, -380, 760, 640), fill=JADE)
            glow_draw.ellipse((420, 1240, 1540, 2300), fill=CORAL)
            glow_draw.ellipse((560, 520, 1080, 1040), fill=GOLD)
            glow = glow.filter(ImageFilter.GaussianBlur(170))
            self.image = Image.blend(self.image, glow, 0.55)
        self.draw = ImageDraw.Draw(self.image)
        self.y = SAFE_TOP

    def text(  # noqa: PLR0913
        self,
        text: str,
        font: ImageFont.FreeTypeFont,
        fill: tuple[int, int, int],
        *,
        max_lines: int = 1,
        gap: int = 24,
        spacing: float = 1.08,
        tracking: int = 0,
    ) -> None:
        """Draw left-aligned text at the cursor, wrapped, and move the cursor below it."""
        ascent, descent = font.getmetrics()
        line_height = round((ascent + descent) * spacing)
        for line in wrap_text(text, font, CONTENT_WIDTH, max_lines):
            if tracking:
                x = MARGIN
                for char in line:
                    self.draw.text((x, self.y), char, font=font, fill=fill)
                    x += font.getlength(char) + tracking
            else:
                self.draw.text((MARGIN, self.y), line, font=font, fill=fill)
            self.y += line_height
        self.y += gap

    def tiles(self, tiles: list[tuple[str, str]], panel: tuple[int, int, int, int], ink: tuple[int, int, int]) -> None:
        """Draw up to four stat tiles in a two-column grid (value over label)."""
        gap = 28
        tile_width = (CONTENT_WIDTH - gap) // 2
        tile_height = 210
        overlay = Image.new("RGBA", self.image.size, (0, 0, 0, 0))
        overlay_draw = ImageDraw.Draw(overlay)
        positions = []
        for i in range(len(tiles)):
            x = MARGIN + (i % 2) * (tile_width + gap)
            y = self.y + (i // 2) * (tile_height + gap)
            positions.append((x, y))
            overlay_draw.rounded_rectangle((x, y, x + tile_width, y + tile_height), radius=28, fill=panel)
        self.image = Image.alpha_composite(self.image.convert("RGBA"), overlay).convert("RGB")
        self.draw = ImageDraw.Draw(self.image)
        for (value, label), (x, y) in zip(tiles, positions, strict=True):
            size = 104
            value_font = serif(size)
            while value_font.getlength(value) > tile_width - 64 and size > MIN_TILE_VALUE_SIZE:
                size -= 8
                value_font = serif(size)
            self.draw.text((x + 34, y + 20), value, font=value_font, fill=ink)
            self.draw.text((x + 36, y + 148), label, font=sans(34, SANS_MEDIUM), fill=ink)
        rows = (len(tiles) + 1) // 2
        self.y += rows * tile_height + (rows - 1) * gap + 56

    def pill(self, text: str, fill: tuple[int, int, int], ink: tuple[int, int, int]) -> None:
        """Draw a rounded label, like the critic title badge."""
        font = serif(54, SERIF_BOLD)
        width = round(font.getlength(text)) + 72
        self.draw.rounded_rectangle(
            (MARGIN, self.y, MARGIN + width, self.y + 96), radius=48, fill=fill, outline=ink, width=5
        )
        self.draw.text((MARGIN + 36, self.y + 12), text, font=font, fill=ink)
        self.y += 96 + 48

    def header(self, ink: tuple[int, int, int]) -> None:
        """Logo, name and address across the top, inside the stories safe zone."""
        logo = Image.open(settings.BASE_DIR / "static" / "images" / "logo-icon.png").convert("RGBA")
        logo = logo.resize((112, 112), Image.Resampling.LANCZOS)
        self.image.paste(logo, (MARGIN - 8, SAFE_TOP), logo)
        self.draw = ImageDraw.Draw(self.image)
        self.draw.text((MARGIN + 124, SAFE_TOP + 14), "PageGoblin Wrapped", font=serif(44, SERIF_BOLD), fill=ink)
        self.draw.text((MARGIN + 126, SAFE_TOP + 68), "pagegoblin.club", font=sans(30, SANS_MEDIUM), fill=ink)
        self.y = SAFE_TOP + 112 + 64

    def png(self) -> bytes:
        """Encode the card as PNG bytes."""
        out = io.BytesIO()
        self.image.save(out, format="PNG", optimize=True)
        return out.getvalue()


def _score(value: float | None, rating_max: int) -> str:
    """Format a rating on the club's scale, e.g. "4.2/5"."""
    return "" if value is None else f"{value:.1f}/{rating_max}"


def _book_block_height(card: Card, book: WrappedBook, max_lines: int) -> int:
    """How tall a book block would be: label, wrapped title, one line under it."""
    title_font = serif(68, SERIF_BOLD)
    ascent, descent = title_font.getmetrics()
    lines = len(wrap_text(book.book.title, title_font, CONTENT_WIDTH, max_lines))
    label_ascent, label_descent = sans(32).getmetrics()
    line_ascent, line_descent = sans(36, SANS_MEDIUM).getmetrics()
    del card
    return (label_ascent + label_descent + 12) + lines * (ascent + descent + 6) + (line_ascent + line_descent + 10)


def _book_block(card: Card, label: str, book: WrappedBook, line: str, ink: tuple[int, int, int]) -> bool:
    """A labeled book title with one line under it, if it fits above the safe bottom.

    Uses two lines for a long title when there's room, one (cut with "…") when there isn't.
    Returns False, drawing nothing, when even one line doesn't fit.
    """
    for max_lines in (2, 1):
        if card.y + _book_block_height(card, book, max_lines) <= SAFE_BOTTOM:
            card.text(label.upper(), sans(32), ink, gap=10, tracking=4)
            card.text(book.book.title, serif(68, SERIF_BOLD), ink, max_lines=max_lines, gap=6, spacing=1.0)
            card.text(line, sans(36, SANS_MEDIUM), ink, gap=48)
            return True
    return False


def render_club_card(wrapped: ClubWrapped) -> bytes:
    """The club's year: big year, club name, books and pages, favorite and most divisive."""
    card = Card(INK, blobs=True)
    card.header(CREAM)
    card.text(str(wrapped.year), serif(250), CORAL, gap=0, spacing=0.92)
    card.text(wrapped.book_club.name, serif(70, SERIF_BOLD), CREAM, max_lines=2, gap=48, spacing=1.02)

    books = len(wrapped.books)
    tiles = [(intcomma(books), f"book{'s' if books != 1 else ''} together")]
    if wrapped.club_pages_read:
        tiles.append((intcomma(wrapped.club_pages_read), "pages read"))
    if wrapped.meetings_held:
        tiles.append((intcomma(wrapped.meetings_held), f"meeting{'s' if wrapped.meetings_held != 1 else ''}"))
    if wrapped.stickers_earned:
        tiles.append((intcomma(wrapped.stickers_earned), "stickers earned"))
    card.tiles(tiles[:4], (255, 245, 208, 22), CREAM)

    favorite = wrapped.favorite_book
    if favorite is not None:
        _book_block(card, "Club favorite", favorite, f"{_score(favorite.average, wrapped.rating_max)} average", CREAM)
    divisive = wrapped.most_divisive_book
    if divisive is not None and divisive is not favorite:
        low, high = divisive.lowest, divisive.highest
        spread = f"Ratings from {low.value:.1f} to {high.value:.1f}" if low and high else "Nobody agreed"
        _book_block(card, "Most divisive", divisive, spread, CREAM)
    return card.png()


def render_you_card(wrapped: ClubWrapped, username: str) -> bytes:
    """The viewer's year in the club."""
    you = wrapped.you
    if you is None:
        msg = "This member didn't read anything with the club that year."
        raise ValueError(msg)
    card = Card(JADE, blobs=False)
    card.header(BLACK)
    card.text(f"MY {wrapped.year} IN", sans(34), (20, 40, 34), gap=4, tracking=6)
    card.text(wrapped.book_club.name, serif(64, SERIF_BOLD), BLACK, max_lines=2, gap=40, spacing=1.02)
    card.text(username, serif(128), BLACK, max_lines=1, gap=40, spacing=0.95)

    tiles = [
        (intcomma(you.books_read), f"book{'s' if you.books_read != 1 else ''} read"),
        (intcomma(you.pages_read), "pages"),
    ]
    if you.average is not None:
        tiles.append((f"{you.average:.1f}", f"my average (of {wrapped.rating_max})"))
    if you.first_to_rate:
        tiles.append((intcomma(you.first_to_rate), "times first to rate"))
    card.tiles(tiles, (0, 0, 0, 26), BLACK)

    if you.critic is not None:
        card.pill(you.critic.title, CREAM, BLACK)
    if you.favorite is not None:
        _book_block(
            card, "My favorite", you.favorite, f"I gave it {_score(you.favorite_rating, wrapped.rating_max)}", BLACK
        )
    return card.png()


def render_card(wrapped: ClubWrapped, kind: str, username: str) -> bytes:
    """Draw one of the shareable cards as PNG bytes."""
    if kind == "club":
        return render_club_card(wrapped)
    if kind == "you":
        return render_you_card(wrapped, username)
    msg = f"Unknown card: {kind}"
    raise ValueError(msg)
