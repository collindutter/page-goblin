"""Shareable PageGoblin Wrapped pictures (#557).

Draws story-sized PNGs (1080x1920, the size Instagram and Messages stories use) from a
club's recap, server-side with Pillow and the app's own fonts, so the picture looks the
same on every phone and needs nothing from the browser. Two cards:

- ``club``: the club's year (books, pages, favorite book, most divisive book).
- ``you``: the viewer's own year in the club (reader persona, books, pages, average, favorite).

The pictures leave out other members' names: they're made to be posted outside the club.
Text in any language draws with the app's fonts plus per-character fallbacks (see FAMILY_FILES
and SCRIPT_FILES); right-to-left names and titles line up on the right.
"""

from __future__ import annotations

import io
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.humanize.templatetags.humanize import intcomma
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from core.services.wrapped_persona import persona_for

if TYPE_CHECKING:
    from core.services.wrapped import ClubWrapped, WrappedBook, WrappedYou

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


# Each face is a chain of fonts: the app's own Latin subset first, then the fonts a character
# falls back to when the one before lacks it (more accented Latin, then Greek, Cyrillic and
# Vietnamese in bold Noto, then Chinese, Japanese and Korean, then monochrome emoji), so names
# and titles in any of those never draw as empty boxes. The shipped files are subsets of OFL
# fonts (static/fonts/OFL-*.txt), about 730 KB together; the web pages don't load them.
FAMILY_FILES = {
    "fraunces": ("fraunces-latin.woff2", "fraunces-latin-ext.woff2", "noto-serif-fallback.woff2"),
    "dm-sans": ("dm-sans-latin.woff2", "dm-sans-latin-ext.woff2", "noto-sans-fallback.woff2"),
}
# Scripts the Latin-based faces don't have, in bold Noto Sans for both faces: Arabic (also Persian
# and Urdu), Hebrew, the main Indic scripts and Thai. Google Fonts' per-script subsets, about
# 320 KB together. Right-to-left and Indic text needs Pillow's raqm layout (HarfBuzz, bundled
# with Pillow, plus FriBiDi: libfribidi0 in the Docker image).
SCRIPT_FILES = tuple(
    f"noto-sans-{script}-bold.woff2"
    for script in (
        "arabic",
        "hebrew",
        "devanagari",
        "bengali",
        "gurmukhi",
        "gujarati",
        "tamil",
        "telugu",
        "kannada",
        "malayalam",
        "thai",
    )
)
EMOJI_FILE = "noto-emoji-bold.woff2"
# Chinese, Japanese and Korean fonts are too big to ship in the repo; the Docker image installs
# Noto Sans CJK (see Dockerfile). The others cover local machines.
CJK_FONT_PATHS = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
)
CJK_FONT_GLOB = "NotoSansCJK*.tt[cf]"
SYSTEM_FONT_DIR = Path("/usr/share/fonts")
# Characters that belong to the character before them: zero-width joiner, variation selectors,
# skin tones, emoji tags and the keycap mark.
JOINERS = {"\u200d", "\ufe0e", "\ufe0f", "\u20e3"}
SKIN_TONES = range(0x1F3FB, 0x1F400)
EMOJI_TAGS = range(0xE0020, 0xE0080)


def font_dir() -> Path:
    """Where the app's font files live."""
    return settings.BASE_DIR / "static" / "fonts"


@lru_cache(maxsize=1)
def cjk_font_path() -> str | None:
    """A font with Chinese, Japanese and Korean characters, if this machine has one."""
    for path in CJK_FONT_PATHS:
        if Path(path).exists():
            return path
    if SYSTEM_FONT_DIR.exists():
        found = sorted(SYSTEM_FONT_DIR.rglob(CJK_FONT_GLOB), key=lambda p: ("Bold" not in p.name, p.name))
        if found:
            return str(found[0])
    return None


@lru_cache(maxsize=128)
def _load(path: str, size: int, weight: int | None) -> ImageFont.FreeTypeFont:
    """Load a font file at a size, setting the weight and optical size if it's a variable font."""
    font = ImageFont.truetype(path, size)
    try:
        axes = font.get_variation_axes()
    except OSError:  # not a variable font
        return font
    values = []
    for axis in axes:
        lowest, highest = axis["minimum"] or 0, axis["maximum"] or 0
        name = axis.get("name")  # Pillow types the axis name as optional
        if name == b"Weight" and weight is not None:
            values.append(max(lowest, min(highest, weight)))
        elif name == b"Optical Size":
            values.append(min(SERIF_OPTICAL_SIZE, highest or SERIF_OPTICAL_SIZE))
        else:
            values.append(axis["default"])
    font.set_variation_by_axes(values)
    return font


@lru_cache(maxsize=16)
def _probe_font(path: str) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, 48, layout_engine=ImageFont.Layout.BASIC)


def _glyph_pixels(path: str, char: str) -> bytes:
    """A character drawn alone with one font, without shaping, as raw pixels."""
    font = _probe_font(path)
    image = Image.new("L", (128, 128))
    ImageDraw.Draw(image).text((32, 32), char, font=font, fill=255)
    return image.tobytes()


@lru_cache(maxsize=16)
def _missing_glyph(path: str) -> bytes:
    """What the font draws for a character it doesn't have (its .notdef box, or nothing)."""
    return _glyph_pixels(path, "\uffff")


@lru_cache(maxsize=8192)
def font_has_char(path: str, char: str) -> bool:
    """Whether a font file has its own glyph for a character."""
    return _glyph_pixels(path, char) != _missing_glyph(path)


def _is_script_file(path: str) -> bool:
    """Whether a font file is one of the SCRIPT_FILES (Arabic, Hebrew, Indic, Thai)."""
    return Path(path).name in SCRIPT_FILES


def is_rtl(text: str) -> bool:
    """Whether text reads right to left: its first letter is Arabic, Hebrew or another such script."""
    for char in text:
        direction = unicodedata.bidirectional(char)
        if direction in {"R", "AL"}:
            return True
        if direction == "L":
            return False
    return False


def _is_joiner(char: str) -> bool:
    code = ord(char)
    return char in JOINERS or code in SKIN_TONES or code in EMOJI_TAGS or unicodedata.category(char) in {"Mn", "Me"}


@dataclass(frozen=True)
class FontStack:
    """One face at one size: the main font plus fallbacks, picked per character.

    Measures and draws like a Pillow font, splitting text into runs that each use the first
    font that has their characters. A character no font has is left out rather than drawn as
    an empty box.
    """

    paths: tuple[str, ...]
    size: int
    weight: int

    @property
    def main(self) -> ImageFont.FreeTypeFont:
        """The face's own font, which sets the line height and baseline."""
        return _load(self.paths[0], self.size, self.weight)

    def getmetrics(self) -> tuple[int, int]:
        """Ascent and descent of the main font."""
        return self.main.getmetrics()

    def covers(self, char: str) -> bool:
        """Whether any font in the stack has the character."""
        return self._path_for(char) is not None

    def _path_for(self, char: str) -> str | None:
        if char.isspace():
            return self.paths[0]
        for path in self.paths:
            if font_has_char(path, char):
                return path
        return None

    def runs(self, text: str) -> list[tuple[str, ImageFont.FreeTypeFont]]:
        """Split text into (text, font) runs, dropping characters no font has.

        A space after Arabic, Hebrew, Indic or Thai letters stays in their run, so a name of
        several words is laid out as one phrase (in the right order for right-to-left text).
        """
        runs: list[list] = []
        for char in unicodedata.normalize("NFC", text):
            if runs and (_is_joiner(char) or (char.isspace() and _is_script_file(runs[-1][1]))):
                runs[-1][0] += char
                continue
            path = self._path_for(char)
            if path is None:
                continue
            if runs and runs[-1][1] == path:
                runs[-1][0] += char
            else:
                runs.append([char, path])
        return [(chunk, _load(path, self.size, self.weight)) for chunk, path in runs]

    def getlength(self, text: str) -> float:
        """Width of the text in pixels."""
        return sum(font.getlength(chunk) for chunk, font in self.runs(text))

    def draw(self, draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, fill: tuple[int, int, int]) -> None:
        """Draw text with its top-left at xy, every run sitting on the main font's baseline.

        Right-to-left text (see ``is_rtl``) puts its runs from right to left, so a Latin word in
        an Arabic name lands where a reader expects it. Each run lays out its own letters.
        """
        x, y = xy
        baseline = y + self.getmetrics()[0]
        runs = self.runs(text)
        if is_rtl(text):
            runs.reverse()
        for chunk, font in runs:
            draw.text((x, baseline), chunk, font=font, fill=fill, anchor="ls")
            x += font.getlength(chunk)


@lru_cache(maxsize=64)
def _font(family: str, size: int, weight: int) -> FontStack:
    """One of the app's faces at a size and weight, with its fallbacks."""
    paths = [str(font_dir() / name) for name in FAMILY_FILES[family] + SCRIPT_FILES]
    cjk = cjk_font_path()
    if cjk is not None:
        paths.append(cjk)
    paths.append(str(font_dir() / EMOJI_FILE))
    return FontStack(tuple(paths), size, weight)


def serif(size: int, weight: int = SERIF_BLACK) -> FontStack:
    """Fraunces, the headline face."""
    return _font("fraunces", size, weight)


def sans(size: int, weight: int = SANS_BOLD) -> FontStack:
    """DM Sans, the body face."""
    return _font("dm-sans", size, weight)


def _is_wide(char: str) -> bool:
    """Chinese, Japanese and Korean characters, which can break onto a new line anywhere."""
    return unicodedata.east_asian_width(char) in {"W", "F"}


def _cut(text: str, font: FontStack, max_width: int) -> str:
    """Shorten text until it fits with an ellipsis after it."""
    if text.endswith("…") and font.getlength(text) <= max_width:
        return text
    text = text.removesuffix("…")
    while text and font.getlength(f"{text}…") > max_width:
        text = text[:-1].rstrip()
    return f"{text}…"


def wrap_text(text: str, font: FontStack, max_width: int, max_lines: int) -> list[str]:
    """Break text into lines that fit, ending with an ellipsis if it runs out of room.

    A word too wide for a line on its own is cut with an ellipsis and the text ends there,
    except Chinese, Japanese and Korean, which break between characters.
    """
    lines: list[str] = []
    current = ""
    for word in unicodedata.normalize("NFC", text).split():
        candidate = f"{current} {word}".strip()
        if font.getlength(candidate) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
        if font.getlength(word) <= max_width:
            continue
        if any(_is_wide(char) for char in word):
            current = ""
            for char in word:
                if current and font.getlength(current + char) > max_width:
                    lines.append(current)
                    current = ""
                current += char
            continue
        current = _cut(word, font, max_width)
        break
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _cut(lines[-1], font, max_width)
    return lines


@lru_cache(maxsize=4)
def card_background(size: tuple[int, int], color: tuple[int, int, int], *, blobs: bool) -> Image.Image:
    """A card's background: a solid color and, optionally, blurred color blobs.

    The blur takes about 80 ms and comes out the same every time, so it's drawn once per process;
    callers get a copy to draw on.
    """
    image = Image.new("RGB", size, color)
    if blobs:
        glow = Image.new("RGB", size, color)
        glow_draw = ImageDraw.Draw(glow)
        glow_draw.ellipse((-420, -380, 760, 640), fill=JADE)
        glow_draw.ellipse((420, 1240, 1540, 2300), fill=CORAL)
        glow_draw.ellipse((560, 520, 1080, 1040), fill=GOLD)
        glow = glow.filter(ImageFilter.GaussianBlur(170))
        image = Image.blend(image, glow, 0.55)
    return image


class Card:
    """A story-sized canvas with a cursor that moves down as things are drawn."""

    def __init__(self, background: tuple[int, int, int], *, blobs: bool) -> None:
        """Start a card with a solid background and, optionally, blurred color blobs."""
        self.image = card_background((WIDTH, HEIGHT), background, blobs=blobs).copy()
        self.draw = ImageDraw.Draw(self.image)
        self.y = SAFE_TOP

    def text(  # noqa: PLR0913
        self,
        text: str,
        font: FontStack,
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
                    font.draw(self.draw, (x, self.y), char, fill)
                    x += font.getlength(char) + tracking
            elif is_rtl(line):
                # Right-to-left lines start at the right edge, as a reader of that script expects
                font.draw(self.draw, (MARGIN + CONTENT_WIDTH - font.getlength(line), self.y), line, fill)
            else:
                font.draw(self.draw, (MARGIN, self.y), line, fill)
            self.y += line_height
        self.y += gap

    def tiles(
        self,
        tiles: list[tuple[str, str]],
        panel: tuple[int, int, int, int],
        ink: tuple[int, int, int],
        *,
        compact: bool = False,
    ) -> None:
        """Draw up to four stat tiles in a two-column grid (value over label).

        Compact tiles are shorter, with smaller gaps, for a card that's short on room.
        """
        if not tiles:
            return
        gap = 20 if compact else 28
        tile_width = (CONTENT_WIDTH - gap) // 2
        tile_height = 176 if compact else 210
        value_top, label_top = (12, 120) if compact else (20, 148)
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
            size = 92 if compact else 104
            value_font = serif(size)
            while value_font.getlength(value) > tile_width - 64 and size > MIN_TILE_VALUE_SIZE:
                size -= 8
                value_font = serif(size)
            value_font.draw(self.draw, (x + 34, y + value_top), value, ink)
            sans(34, SANS_MEDIUM).draw(self.draw, (x + 36, y + label_top), label, ink)
        rows = (len(tiles) + 1) // 2
        self.y += rows * tile_height + (rows - 1) * gap + (36 if compact else 56)

    def pill(
        self, text: str, fill: tuple[int, int, int], ink: tuple[int, int, int], *, gap: int = 48, size: int = 54
    ) -> None:
        """Draw a rounded label, like the critic title badge; a label too wide for the card shrinks."""
        font = serif(size, SERIF_BOLD)
        while font.getlength(text) + 72 > CONTENT_WIDTH and size > MIN_TILE_VALUE_SIZE:
            size -= 4
            font = serif(size, SERIF_BOLD)
        height = size + 42
        width = round(font.getlength(text)) + 72
        self.draw.rounded_rectangle(
            (MARGIN, self.y, MARGIN + width, self.y + height), radius=height // 2, fill=fill, outline=ink, width=5
        )
        font.draw(self.draw, (MARGIN + 36, self.y + round(size * 12 / 54)), text, ink)
        self.y += height + gap

    def header(self, ink: tuple[int, int, int]) -> None:
        """Logo, name and address across the top, inside the stories safe zone."""
        logo = Image.open(settings.BASE_DIR / "static" / "images" / "logo-icon.png").convert("RGBA")
        logo = logo.resize((112, 112), Image.Resampling.LANCZOS)
        self.image.paste(logo, (MARGIN - 8, SAFE_TOP), logo)
        self.draw = ImageDraw.Draw(self.image)
        serif(44, SERIF_BOLD).draw(self.draw, (MARGIN + 124, SAFE_TOP + 14), "PageGoblin Wrapped", ink)
        sans(30, SANS_MEDIUM).draw(self.draw, (MARGIN + 126, SAFE_TOP + 68), "pagegoblin.club", ink)
        self.y = SAFE_TOP + 112 + 64

    def png(self) -> bytes:
        """Encode the card as PNG bytes."""
        out = io.BytesIO()
        # zlib level 6 rather than optimize=True: about 8x less CPU for a file about 15% bigger
        self.image.save(out, format="PNG", compress_level=6)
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


def _count(number: int, singular: str, plural: str) -> tuple[str, str]:
    """A stat tile: the number and the label that goes with it ("1 sticker", "2 stickers")."""
    return intcomma(number), singular if number == 1 else plural


def render_club_card(wrapped: ClubWrapped) -> bytes:
    """The club's year: big year, club name, books and pages, favorite and most divisive."""
    card = Card(INK, blobs=True)
    card.header(CREAM)
    card.text(str(wrapped.year), serif(250), CORAL, gap=0, spacing=0.92)
    card.text(wrapped.book_club.name, serif(70, SERIF_BOLD), CREAM, max_lines=2, gap=48, spacing=1.02)

    tiles = []
    if wrapped.books:
        tiles.append(_count(len(wrapped.books), "book together", "books together"))
    if wrapped.club_pages_read:
        tiles.append(_count(wrapped.club_pages_read, "page read", "pages read"))
    if wrapped.meetings_held:
        tiles.append(_count(wrapped.meetings_held, "meeting", "meetings"))
    if wrapped.stickers_earned:
        tiles.append(_count(wrapped.stickers_earned, "sticker earned", "stickers earned"))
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


# How hard the "you" card squeezes to keep "My favorite" on it: 0 is roomy, then the club name
# goes to one line, then tiles, gaps and the name get tighter.
YOU_CARD_SQUEEZES = 3


def draw_you_card(wrapped: ClubWrapped, you: WrappedYou, username: str, squeeze: int) -> tuple[Card, bool]:
    """Draw the "you" card; also says whether the favorite (if any) made it on."""
    tight = squeeze >= 2  # noqa: PLR2004
    card = Card(JADE, blobs=False)
    card.header(BLACK)
    card.text(f"MY {wrapped.year} IN", sans(34), (20, 40, 34), gap=4, tracking=6)
    card.text(
        wrapped.book_club.name,
        serif(64, SERIF_BOLD),
        BLACK,
        max_lines=1 if squeeze else 2,
        gap=28 if tight else 40,
        spacing=1.02,
    )
    card.text(username, serif(112 if tight else 128), BLACK, max_lines=1, gap=28 if tight else 40, spacing=0.95)
    # The reader persona is the card's headline; it takes the critic badge's place (#758).
    persona = persona_for(wrapped)
    if persona is not None:
        card.text("MY READER TYPE", sans(32), (20, 40, 34), gap=12, tracking=6)
        card.pill(persona.name, CREAM, BLACK, gap=36 if tight else 52, size=68 if tight else 80)

    tiles = []
    if you.books_read:
        tiles.append(_count(you.books_read, "book read", "books read"))
    if you.pages_read:
        tiles.append(_count(you.pages_read, "page", "pages"))
    if you.average is not None:
        tiles.append((f"{you.average:.1f}", f"my average (of {wrapped.rating_max})"))
    if you.first_to_rate:
        tiles.append(_count(you.first_to_rate, "time first to rate", "times first to rate"))
    card.tiles(tiles, (0, 0, 0, 26), BLACK, compact=tight)

    if you.critic is not None and persona is None:
        card.pill(you.critic.title, CREAM, BLACK, gap=32 if tight else 48)
    if you.favorite is None:
        return card, True
    line = f"I gave it {_score(you.favorite_rating, wrapped.rating_max)}"
    return card, _book_block(card, "My favorite", you.favorite, line, BLACK)


def render_you_card(wrapped: ClubWrapped, username: str) -> bytes:
    """The viewer's year in the club.

    "My favorite" always makes it on: when it doesn't fit, the card is drawn again tighter.
    """
    you = wrapped.you
    if you is None:
        msg = "This member didn't read anything with the club that year."
        raise ValueError(msg)
    card, fits = draw_you_card(wrapped, you, username, 0)
    squeeze = 0
    while not fits and squeeze < YOU_CARD_SQUEEZES - 1:
        squeeze += 1
        card, fits = draw_you_card(wrapped, you, username, squeeze)
    return card.png()


def render_card(wrapped: ClubWrapped, kind: str, username: str) -> bytes:
    """Draw one of the shareable cards as PNG bytes."""
    if kind == "club":
        return render_club_card(wrapped)
    if kind == "you":
        return render_you_card(wrapped, username)
    msg = f"Unknown card: {kind}"
    raise ValueError(msg)
