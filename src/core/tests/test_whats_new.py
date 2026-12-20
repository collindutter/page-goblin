"""Tests for the What's new page, its release notes file and the dashboard notice."""

import re
import tomllib
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

from core import whats_new
from core.models import User
from core.whats_new import (
    DEFAULT_HIGHLIGHT_ICON,
    MAX_HIGHLIGHTS,
    NOTES_PATH,
    UNRELEASED,
    Highlight,
    combine_releases,
    highlights_for,
    parse_highlight,
    parse_notes,
    published_releases,
    releases_since,
    stamp_unreleased,
    version_key,
)
from core.whats_new_links import TRY_IT_TARGETS, try_it_url

NOTES = """# What's new

<!--
- This bullet is inside a comment and must not show up.
-->

## Unreleased

### Meetings
- Not released yet.

## 0.10.0 (December 20, 2026)

### Highlights
- [fa-calendar-check] RSVP from anywhere: Answer from the meeting page too. {try: rating-scale}
- Book notes

### Meetings
- RSVP from the meeting page.

### Books
- Notes on books.

## 0.9.1 (December 19, 2026)

### Highlights
- [fa-handshake] Promise votes: Vote while you're still reading. {try: rsvp}

### Meetings
- RSVP to meetings.

### Voting
- Vote by promising.

## 0.9.0 (December 18, 2026)
- A note with no group.

## 0.8.0 (December 1, 2026)
"""


def _page(response) -> str:
    """Response HTML with runs of whitespace collapsed, so wrapped template lines compare cleanly."""
    return re.sub(r"\s+", " ", response.content.decode())


@pytest.fixture
def notes_file(tmp_path, monkeypatch, settings):
    """Point the app at a small notes file and pretend 0.10.0 is running."""
    path = tmp_path / "whats_new.md"
    path.write_text(NOTES, encoding="utf-8")
    monkeypatch.setattr(whats_new, "NOTES_PATH", path)
    settings.APP_VERSION = "0.10.0"
    return path


class TestParseNotes:
    """The notes file turns into releases, groups and notes."""

    def test_versions_dates_and_groups(self):
        """Each version keeps its date, its groups in order, and its notes."""
        releases = parse_notes(NOTES)
        assert [r.version for r in releases] == [UNRELEASED, "0.10.0", "0.9.1", "0.9.0"]
        newest = releases[1]
        assert newest.date == "December 20, 2026"
        assert [(g.name, g.notes) for g in newest.groups] == [
            ("Meetings", ["RSVP from the meeting page."]),
            ("Books", ["Notes on books."]),
        ]

    def test_comments_are_ignored(self):
        """Bullets inside HTML comments are instructions, not notes."""
        notes = [note for r in parse_notes(NOTES) for g in r.groups for note in g.notes]
        assert "This bullet is inside a comment and must not show up." not in notes

    def test_notes_without_a_group(self):
        """A note straight under a version gets an unnamed group."""
        release = next(r for r in parse_notes(NOTES) if r.version == "0.9.0")
        assert [(g.name, g.notes) for g in release.groups] == [("", ["A note with no group."])]

    def test_versions_without_notes_are_dropped(self):
        """A version heading with nothing under it doesn't show as an empty release."""
        assert "0.8.0" not in [r.version for r in parse_notes(NOTES)]

    def test_version_key_sorts_numerically(self):
        """0.10.0 is newer than 0.9.1, and junk sorts before everything."""
        assert version_key("0.10.0") > version_key("0.9.1")
        assert version_key("v0.9.1") == (0, 9, 1)
        assert version_key("unknown") < version_key("0.0.1")
        assert version_key("") < version_key("0.0.1")


class TestPublishedReleases:
    """Only released versions are shown, newest first."""

    def test_unreleased_is_hidden(self, notes_file):
        """Notes under Unreleased never reach members."""
        assert [r.version for r in published_releases()] == ["0.10.0", "0.9.1", "0.9.0"]

    def test_releases_since(self, notes_file):
        """Only versions newer than the one given come back."""
        assert [r.version for r in releases_since("0.9.0")] == ["0.10.0", "0.9.1"]
        assert releases_since("0.10.0") == []

    def test_combine_releases(self, notes_file):
        """Several releases roll into one set of groups, newest notes first."""
        groups = combine_releases(releases_since("0.9.0"))
        assert [(g.name, g.notes) for g in groups] == [
            ("Meetings", ["RSVP from the meeting page.", "RSVP to meetings."]),
            ("Books", ["Notes on books."]),
            ("Voting", ["Vote by promising."]),
        ]


class TestHighlights:
    """Headline features are written per release and lead the page."""

    def test_parsed_apart_from_notes(self):
        """Highlights don't become a group and don't count as notes."""
        newest = parse_notes(NOTES)[1]
        assert newest.highlights == [
            Highlight("RSVP from anywhere", "Answer from the meeting page too.", "fa-calendar-check", "rating-scale"),
            Highlight("Book notes", "", DEFAULT_HIGHLIGHT_ICON),
        ]
        assert "Highlights" not in [g.name for g in newest.groups]
        assert newest.note_count == 2

    def test_parse_highlight(self):
        """The icon is optional, only the first colon splits, and a bad icon stays text."""
        assert parse_highlight("Votes: Vote now: really") == Highlight(
            "Votes", "Vote now: really", DEFAULT_HIGHLIGHT_ICON
        )
        assert parse_highlight("[fa-lock] Notes") == Highlight("Notes", "", "fa-lock")
        assert parse_highlight("[<b>] Notes: x").icon == DEFAULT_HIGHLIGHT_ICON

    def test_parse_try_it_key(self):
        """A trailing {try: key} becomes the Try it target and leaves the text."""
        highlight = parse_highlight("[fa-lock] Notes: Only you see them. {try: notes}")
        assert highlight == Highlight("Notes", "Only you see them.", "fa-lock", "notes")
        assert parse_highlight("Notes: No button.").try_key == ""

    def test_behind_sees_every_missed_release(self, notes_file):
        """Someone behind gets the highlights of each release they missed, newest first."""
        titles = [h.title for h in highlights_for(releases_since("0.9.0"), published_releases())]
        assert titles == ["RSVP from anywhere", "Book notes", "Promise votes"]

    def test_caught_up_sees_newest(self, notes_file):
        """Someone caught up still sees the newest release's highlights."""
        titles = [h.title for h in highlights_for([], published_releases())]
        assert titles == ["RSVP from anywhere", "Book notes"]

    def test_capped(self, notes_file):
        """However many releases were missed, the page shows at most MAX_HIGHLIGHTS."""
        release = parse_notes(NOTES)[1]
        many = [release] * (MAX_HIGHLIGHTS + 2)
        assert len(highlights_for(many, published_releases())) == MAX_HIGHLIGHTS


class TestStampUnreleased:
    """The bump task turns Unreleased into the new version."""

    def test_stamps_version_and_date(self):
        """Unreleased notes move under the new version and a fresh Unreleased starts."""
        stamped = stamp_unreleased(NOTES, "0.10.1", "December 21, 2026")
        releases = parse_notes(stamped)
        assert releases[0].version == "0.10.1"
        assert releases[0].date == "December 21, 2026"
        assert releases[0].groups[0].notes == ["Not released yet."]
        assert f"## {UNRELEASED}\n\n## 0.10.1 (December 21, 2026)" in stamped

    def test_empty_unreleased_is_left_alone(self):
        """A bump with nothing to announce doesn't add an empty version."""
        stamped = stamp_unreleased(NOTES, "0.10.1", "December 21, 2026")
        assert stamp_unreleased(stamped, "0.10.2", "December 22, 2026") == stamped

    def test_no_unreleased_heading(self):
        """A file without an Unreleased heading is left as it is."""
        text = "## 0.1.0 (January 1, 2026)\n- First.\n"
        assert stamp_unreleased(text, "0.1.1", "January 2, 2026") == text


class TestRealNotesFile:
    """The checked-in notes file stays readable and in step with the version."""

    def test_parses_with_dates(self):
        """Every released version in the real file has notes and a date."""
        releases = parse_notes(NOTES_PATH.read_text(encoding="utf-8"))
        published = [r for r in releases if r.version != UNRELEASED]
        assert published
        assert all(r.date and r.note_count for r in published)

    def test_highlights_have_titles_and_icons(self):
        """Every highlight in the real file has a title, a line and an icon, at most 3 per release."""
        for release in parse_notes(NOTES_PATH.read_text(encoding="utf-8")):
            assert len(release.highlights) <= 3
            for highlight in release.highlights:
                assert highlight.title
                assert highlight.text
                assert highlight.icon.startswith("fa-")
                assert not highlight.try_key or highlight.try_key in TRY_IT_TARGETS

    def test_nothing_newer_than_the_running_version(self):
        """A released version newer than pyproject's would never be shown, so it's a mistake."""
        pyproject = Path(settings.BASE_DIR).parent / "pyproject.toml"
        version = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
        releases = parse_notes(NOTES_PATH.read_text(encoding="utf-8"))
        published = [r.version for r in releases if r.version != UNRELEASED]
        assert all(version_key(v) <= version_key(version) for v in published)


@pytest.mark.django_db
class TestUserVersions:
    """Users remember the version they last used and the notes they've seen."""

    def test_new_users_start_caught_up(self, notes_file):
        """Someone who just signed up has nothing to catch up on."""
        user = User.objects.create_user(username="newbie", password="x")
        assert user.whats_new_seen_version == "0.10.0"
        assert user.unseen_releases() == []

    def test_unseen_releases(self, notes_file, user):
        """Releases newer than the seen version are unseen."""
        user.whats_new_seen_version = "0.9.0"
        assert [r.version for r in user.unseen_releases()] == ["0.10.0", "0.9.1"]

    def test_mark_seen(self, notes_file, user):
        """Marking as seen moves the user up to the running version."""
        user.whats_new_seen_version = "0.9.0"
        user.save()
        user.mark_whats_new_seen()
        user.refresh_from_db()
        assert user.whats_new_seen_version == "0.10.0"

    def test_mark_seen_never_goes_backwards(self, notes_file, user):
        """An older server (say, mid-deploy) doesn't undo what a newer one recorded."""
        user.whats_new_seen_version = "0.11.0"
        user.save()
        user.mark_whats_new_seen()
        user.refresh_from_db()
        assert user.whats_new_seen_version == "0.11.0"

    def test_middleware_records_last_used_version(self, notes_file, client, user):
        """Any signed-in page view records the version the user is on."""
        assert user.last_used_version == ""
        client.force_login(user)
        client.get(reverse("index"))
        user.refresh_from_db()
        assert user.last_used_version == "0.10.0"


@pytest.mark.django_db
class TestWhatsNewPage:
    """The page leads with what's new since the last visit, then the full history."""

    @pytest.fixture
    def behind_user(self, notes_file, user):
        """A user who last caught up on 0.9.0."""
        user.whats_new_seen_version = "0.9.0"
        user.save()
        return user

    def test_signed_out_goes_to_login(self, client, notes_file):
        """The page is for signed-in members only."""
        response = client.get(reverse("whats_new"))
        assert response.status_code == 302
        assert reverse("account_login") in response["Location"]

    def test_shows_whats_new_since_last_visit(self, client, behind_user):
        """The summary names both versions and rolls up every note since."""
        client.force_login(behind_user)
        response = client.get(reverse("whats_new"))
        content = _page(response)
        assert response.status_code == 200
        assert "New since your last visit" in content
        assert "4 updates · you were on v0.9.0, you're now on v0.10.0" in content
        summary = content.split('id="whats-new-since"')[1].split("Every update")[0]
        assert "RSVP from the meeting page." in summary
        assert "Vote by promising." in summary
        assert "A note with no group." not in summary

    def test_highlights_lead_the_page(self, client, behind_user):
        """Highlights come before the summary, with their titles and lines."""
        client.force_login(behind_user)
        content = _page(client.get(reverse("whats_new")))
        assert content.index('id="whats-new-highlights"') < content.index('id="whats-new-since"')
        highlights = content.split('id="whats-new-highlights"')[1].split('id="whats-new-since"')[0]
        assert "RSVP from anywhere" in highlights
        assert "Promise votes" in highlights
        assert "Answer from the meeting page too." in highlights
        assert "fa-calendar-check" in highlights
        assert f'href="{reverse("account_rating_scale")}"' in highlights
        # The promise highlight points at an upcoming meeting, and there is none, so it has no button.
        assert highlights.count('aria-label="Try it') == 1

    def test_history_lists_every_release(self, client, behind_user):
        """The full history shows every released version and nothing unreleased."""
        client.force_login(behind_user)
        content = _page(client.get(reverse("whats_new")))
        history = content.split("Every update")[1]
        for version in ("v0.10.0", "v0.9.1", "v0.9.0"):
            assert version in history
        assert "Not released yet." not in content

    def test_opening_the_page_marks_seen(self, client, behind_user):
        """After one visit the user is caught up, and a reload says so."""
        client.force_login(behind_user)
        client.get(reverse("whats_new"))
        behind_user.refresh_from_db()
        assert behind_user.whats_new_seen_version == "0.10.0"
        content = _page(client.get(reverse("whats_new")))
        assert "New since your last visit" not in content
        assert "You're all caught up on v0.10.0." in content

    def test_post_dismisses(self, client, behind_user):
        """The dashboard notice's dismiss button marks the notes as seen."""
        client.force_login(behind_user)
        response = client.post(reverse("whats_new"))
        assert response.status_code == 204
        behind_user.refresh_from_db()
        assert behind_user.whats_new_seen_version == "0.10.0"


@pytest.mark.django_db
class TestDashboardNotice:
    """The dashboard points members at the page after an update, and the menu shows a dot."""

    def test_notice_and_dot_when_behind(self, client, notes_file, user):
        """A member with unseen notes sees the notice with the count, and the menu dot."""
        user.whats_new_seen_version = "0.9.0"
        user.save()
        client.force_login(user)
        content = _page(client.get(reverse("index")))
        assert 'id="whats-new-notice"' in content
        assert "Page Goblin has 4 new updates" in content
        assert "pg-nav-dot" in content

    def test_nothing_when_caught_up(self, client, notes_file, user):
        """A member who's caught up sees no notice and no dot, but still has the menu link."""
        client.force_login(user)
        content = _page(client.get(reverse("index")))
        assert 'id="whats-new-notice"' not in content
        assert "pg-nav-dot" not in content
        assert reverse("whats_new") in content


@pytest.mark.django_db
class TestTryItTargets:
    """Each Try it key opens the member's own copy of the feature, or hides the button."""

    def test_no_club(self, user):
        """With no club there's nothing club-shaped to open, but account pages still work."""
        assert try_it_url("rating-scale", user) == reverse("account_rating_scale")
        assert try_it_url("stickers", user) == reverse("public_profile", args=[user.username]) + "#stickers-heading"
        for key in ("recommend", "notes", "rsvp", "promise-vote"):
            assert try_it_url(key, user) is None
        assert try_it_url("nope", user) is None

    def test_current_book(self, user, book_club, book):
        """Notes and recommendations open the club's current book."""
        book_club.set_current_book(book, set_by_user=user)
        page = reverse("book_detail", args=[book_club.id, book.id])
        assert try_it_url("notes", user) == page + "#my-notes"
        assert try_it_url("recommend", user) == page + "#recommendations"

    def test_upcoming_meeting(self, user, upcoming_meeting, meeting):
        """RSVP opens the next upcoming meeting, not a past one."""
        expected = reverse("meeting_detail", args=[upcoming_meeting.book_club_id, upcoming_meeting.id])
        assert try_it_url("rsvp", user) == expected

    def test_open_poll(self, user, active_poll, poll):
        """A promise vote opens a poll that's open for voting, not one still taking suggestions."""
        assert try_it_url("promise-vote", user) == reverse(
            "poll_detail", args=[active_poll.book_club_id, active_poll.id]
        )

    def test_other_clubs_are_ignored(self, other_user, upcoming_meeting):
        """Someone outside the club doesn't get sent to its meeting."""
        assert try_it_url("rsvp", other_user) is None


@pytest.mark.django_db
class TestRateInWordsLink:
    """The rating picker points members on the default scale at their own words."""

    @pytest.fixture
    def book_page(self, user, book_club, book):
        """The current book's page."""
        book_club.set_current_book(book, set_by_user=user)
        return reverse("book_detail", args=[book_club.id, book.id])

    def test_shown_on_default_scale(self, client, user, book_page):
        """Someone who hasn't picked a scale sees the link next to the stars."""
        client.force_login(user)
        content = _page(client.get(book_page))
        assert "Rate in your own words" in content
        assert reverse("account_rating_scale") in content

    @pytest.mark.parametrize("preference", ["five_star", "ten_point"])
    def test_hidden_once_a_scale_is_picked(self, client, user, book_page, preference):
        """Someone who already picked a scale in settings doesn't get the nudge."""
        user.rating_scale_preference = preference
        user.save()
        client.force_login(user)
        assert "Rate in your own words" not in _page(client.get(book_page))

    def test_on_the_current_book_card(self, client, user, book_club, book):
        """The club page's current book card has it too."""
        book_club.set_current_book(book, set_by_user=user)
        client.force_login(user)
        assert "Rate in your own words" in _page(client.get(reverse("book_club_detail", args=[book_club.id])))
