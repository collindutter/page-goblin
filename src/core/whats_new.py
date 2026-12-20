"""Member-facing release notes for the What's new page.

The notes live in ``whats_new.md`` next to this file. Its format is deliberately small:

- ``## Unreleased`` collects notes for the next release. It is never shown.
- ``## 0.39.1 (December 19, 2026)`` starts a released version.
- ``### Meetings`` starts a group inside a version.
- ``- Some change`` is one note.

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


@dataclass
class Release:
    """One version's notes."""

    version: str
    date: str = ""
    groups: list[NoteGroup] = field(default_factory=list)

    @property
    def note_count(self) -> int:
        """How many notes this release has."""
        return sum(len(group.notes) for group in self.groups)

    def add_note(self, group_name: str, text: str) -> None:
        """Add a note under ``group_name``, creating the group if needed."""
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
