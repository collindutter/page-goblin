"""Member-facing release notes for the What's new page.

The notes live in ``whats_new.md`` next to this file. Its format is deliberately small:

- ``## Unreleased`` collects notes for the next release. It is never shown.
- ``## 0.39.1 (December 19, 2026)`` starts a released version.
- ``### Meetings`` starts a group inside a version.
- ``- Some change`` is one note.
- ``### Highlights`` is special: each line is one of the release's headline features, shown as a
  card at the top of the page, written ``- [fa-icon-name] Short title: One plain line. {try: key}``.
  The icon (a Font Awesome solid icon name) and the ``{try: key}`` are optional; the key picks
  where the card's Try it button goes (see ``core/whats_new_links.py``). Highlights don't count as notes, so each one
  should also have its plain line in a normal group.

Everything else (the title, HTML comments, blank lines) is ignored.

``mise run bump:*`` runs this file as a script to stamp Unreleased with the new version:

    python src/core/whats_new.py 0.39.2
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo

NOTES_PATH = Path(__file__).with_name("whats_new.md")
UNRELEASED = "Unreleased"

_VERSION_HEADING = re.compile(r"^##\s+(?P<version>[^\s(]+)\s*(?:\((?P<date>[^)]*)\))?\s*$")
_GROUP_HEADING = re.compile(r"^###\s+(?P<name>.+?)\s*$")
_NOTE = re.compile(r"^[-*]\s+(?P<text>.+?)\s*$")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_TRY_IT = re.compile(r"\s*\{try:\s*(?P<key>[a-z0-9-]+)\s*\}\s*$")
_HIGHLIGHT = re.compile(r"^(?:\[(?P<icon>fa-[a-z0-9-]+)\]\s+)?(?P<title>[^:]+?)(?::\s+(?P<text>.+))?$")

HIGHLIGHTS = "Highlights"
DEFAULT_HIGHLIGHT_ICON = "fa-star"
MAX_HIGHLIGHTS = 6


def version_key(version: str) -> tuple[int, ...]:
    """Turn ``"0.39.1"`` into ``(0, 39, 1)`` so versions sort numerically.

    Anything that isn't a dotted number (blank, ``"unknown"``) sorts before every real version.
    """
    try:
        return tuple(int(part) for part in version.strip().lstrip("v").split("."))
    except ValueError:
        return ()


@dataclass
class NoteGroup:
    """A heading and the notes under it."""

    name: str
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Highlight:
    """One headline feature: a short title, one plain line and an icon."""

    title: str
    text: str = ""
    icon: str = DEFAULT_HIGHLIGHT_ICON
    try_key: str = ""


def parse_highlight(line: str) -> Highlight:
    """Read ``[fa-icon] Title: text {try: key}`` into a Highlight. Only the title is required."""
    line = line.strip()
    try_key = ""
    if try_match := _TRY_IT.search(line):
        try_key = try_match["key"]
        line = line[: try_match.start()].strip()
    match = _HIGHLIGHT.match(line)
    if match is None:  # Only an unusable icon in brackets can fail; keep the words as the title.
        return Highlight(title=line, try_key=try_key)
    return Highlight(
        title=match["title"].strip(),
        text=(match["text"] or "").strip(),
        icon=match["icon"] or DEFAULT_HIGHLIGHT_ICON,
        try_key=try_key,
    )


@dataclass
class Release:
    """One version's notes."""

    version: str
    date: str = ""
    groups: list[NoteGroup] = field(default_factory=list)
    highlights: list[Highlight] = field(default_factory=list)

    @property
    def note_count(self) -> int:
        """How many notes this release has."""
        return sum(len(group.notes) for group in self.groups)

    def add_note(self, group_name: str, text: str) -> None:
        """Add a note under ``group_name``, creating the group if needed.

        Lines under the Highlights heading become highlights instead of notes.
        """
        if group_name == HIGHLIGHTS:
            self.highlights.append(parse_highlight(text))
            return
        for group in self.groups:
            if group.name == group_name:
                group.notes.append(text)
                return
        self.groups.append(NoteGroup(group_name, [text]))


def parse_notes(text: str) -> list[Release]:
    """Parse the notes file into releases, newest first, including Unreleased."""
    releases: list[Release] = []
    current: Release | None = None
    group_name = ""
    for raw_line in _COMMENT.sub("", text).splitlines():
        line = raw_line.strip()
        if match := _VERSION_HEADING.match(line):
            current = Release(version=match["version"], date=(match["date"] or "").strip())
            releases.append(current)
            group_name = ""
        elif match := _GROUP_HEADING.match(line):
            group_name = match["name"]
        elif (match := _NOTE.match(line)) and current is not None:
            current.add_note(group_name, match["text"])
    return [release for release in releases if release.note_count]


@cache
def _published_releases_from(path: Path) -> tuple[Release, ...]:
    releases = parse_notes(path.read_text(encoding="utf-8")) if path.exists() else []
    published = [release for release in releases if release.version != UNRELEASED]
    return tuple(sorted(published, key=lambda release: version_key(release.version), reverse=True))


def published_releases() -> tuple[Release, ...]:
    """Every released version with notes, newest first. Read once per process."""
    return _published_releases_from(NOTES_PATH)


def releases_since(version: str, releases: tuple[Release, ...] | None = None) -> list[Release]:
    """Releases newer than ``version``, newest first."""
    if releases is None:
        releases = published_releases()
    seen = version_key(version)
    return [release for release in releases if version_key(release.version) > seen]


def combine_releases(releases: list[Release]) -> list[NoteGroup]:
    """Roll several releases into one list of groups, newest notes first in each group.

    Groups keep the order they first appear in, newest release first, so the summary reads
    like one release.
    """
    combined = Release(version="")
    for release in releases:
        for group in release.groups:
            for note in group.notes:
                combined.add_note(group.name, note)
    return combined.groups


def highlights_for(new_releases: list[Release], releases: tuple[Release, ...]) -> list[Highlight]:
    """The highlights to lead the page with, newest first, at most MAX_HIGHLIGHTS.

    Someone behind sees the highlights of every release they missed. Someone caught up sees
    the newest release that has any, so a friend opening a shared link still gets them.
    """
    source = new_releases or next(([release] for release in releases if release.highlights), [])
    return [highlight for release in source for highlight in release.highlights][:MAX_HIGHLIGHTS]


def stamp_unreleased(text: str, version: str, date: str) -> str:
    """Turn ``## Unreleased`` into ``## <version> (<date>)`` and start a new, empty Unreleased.

    Leaves the text alone when there is no Unreleased section or it has no notes, so a bump with
    nothing to announce doesn't add an empty version.
    """
    heading = re.compile(rf"^##\s+{UNRELEASED}\s*$", re.MULTILINE)
    match = heading.search(text)
    if match is None:
        return text
    unreleased = next((r for r in parse_notes(text) if r.version == UNRELEASED), None)
    if unreleased is None:
        return text
    replacement = f"## {UNRELEASED}\n\n## {version} ({date})"
    return text[: match.start()] + replacement + text[match.end() :]


def stamp_notes_file(version: str, path: Path = NOTES_PATH) -> None:
    """Stamp the notes file's Unreleased section with ``version`` and today's Pacific date."""
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    date = f"{today:%B} {today.day}, {today.year}"
    path.write_text(stamp_unreleased(path.read_text(encoding="utf-8"), version, date), encoding="utf-8")


if __name__ == "__main__":
    stamp_notes_file(sys.argv[1])
