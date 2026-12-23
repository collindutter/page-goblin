"""Tests for recording who has opened Wrapped, and the wrapped_views command (#799)."""

from datetime import date
from http import HTTPStatus
from io import StringIO
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from core.models import WrappedView
from core.tests.test_wrapped import YEAR, _book, _finish

if TYPE_CHECKING:
    from collections.abc import Iterator


def _run(*args: str) -> str:
    out = StringIO()
    call_command("wrapped_views", *args, stdout=out)
    return out.getvalue()


def _recap_url(book_club, year: int = YEAR) -> str:
    return reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": year})


def _shares_url(book_club, year: int = YEAR) -> str:
    return reverse("book_club_wrapped_shares", kwargs={"book_club_id": book_club.id, "year": year})


@pytest.fixture(autouse=True)
def _wrapped_season(settings) -> Iterator[None]:
    """Wrapped is on, and today is in this season."""
    settings.WRAPPED_ENABLED = True
    with patch("core.services.wrapped.wrapped_today", return_value=date(YEAR, 12, 20)):
        yield


@pytest.fixture
def outsider(db):
    """Someone in no club."""
    return get_user_model().objects.create_user(username="outsider", email="out@example.com", password="testpass123")


@pytest.fixture
def ready(book_club, user, other_user, other_membership, book_club_config):
    """A two-member club that finished a book this year."""
    _finish(book_club, _book("Finished"), user)
    return book_club


@pytest.mark.smoke
class TestRecordingViews:
    """Opening the recap records the member, the club and the year."""

    def test_first_open_records_one_view(self, client, ready, user):
        """The first opening makes a row with both times set and a count of one."""
        client.force_login(user)

        response = client.get(_recap_url(ready))

        assert response.status_code == HTTPStatus.OK
        view = WrappedView.objects.get()
        assert (view.user, view.book_club, view.year) == (user, ready, YEAR)
        assert view.view_count == 1
        assert view.first_viewed_at == view.last_viewed_at
        assert view.share_count == 0
        assert view.last_shared_at is None

    def test_opening_again_counts_up_and_keeps_first_time(self, client, ready, user):
        """Later openings bump the count and the last time, not the first."""
        client.force_login(user)
        client.get(_recap_url(ready))
        first = WrappedView.objects.get().first_viewed_at

        client.get(_recap_url(ready))
        client.get(_recap_url(ready))

        view = WrappedView.objects.get()
        assert view.view_count == 3
        assert view.first_viewed_at == first
        assert view.last_viewed_at > first

    def test_each_member_gets_their_own_row(self, client, ready, user, other_user):
        """Two members opening the same recap make two rows."""
        for member in (user, other_user):
            client.force_login(member)
            client.get(_recap_url(ready))

        assert WrappedView.objects.filter(book_club=ready, year=YEAR).count() == 2

    def test_signed_out_and_refused_visits_record_nothing(self, client, ready, user, settings):
        """Only members who actually see the recap are counted."""
        client.get(_recap_url(ready))
        client.force_login(user)
        settings.WRAPPED_ENABLED = False
        client.get(_recap_url(ready))

        assert not WrappedView.objects.exists()

    def test_a_race_on_the_first_open_still_counts_both(self, ready, user):
        """If a parallel request made the row first, this opening bumps it instead of failing."""
        WrappedView.objects.record_view(ready, user, YEAR)  # the parallel request's row

        # This request's UPDATE ran before that row existed, so it goes on to create one.
        WrappedView.objects._create_or_bump(ready, user, YEAR, now=timezone.now(), view_count=1)  # noqa: SLF001

        assert WrappedView.objects.get().view_count == 2

    def test_one_row_per_member_club_and_year(self, ready, user):
        """The table can't hold two rows for the same member, club and year."""
        WrappedView.objects.create(book_club=ready, user=user, year=YEAR, view_count=1)

        with pytest.raises(IntegrityError):
            WrappedView.objects.create(book_club=ready, user=user, year=YEAR, view_count=1)


@pytest.mark.smoke
class TestRecordingShares:
    """Tapping Share counts a share for the member."""

    def test_share_tap_counts(self, client, ready, user):
        """A POST from the Share button bumps the share count and time."""
        client.force_login(user)
        client.get(_recap_url(ready))

        response = client.post(_shares_url(ready))
        client.post(_shares_url(ready))

        assert response.status_code == HTTPStatus.NO_CONTENT
        view = WrappedView.objects.get()
        assert view.share_count == 2
        assert view.last_shared_at is not None
        assert view.view_count == 1

    def test_share_without_a_recorded_view_counts_the_view_too(self, client, ready, user):
        """A share means the recap was open, so the member shows as having opened it."""
        client.force_login(user)

        client.post(_shares_url(ready))

        view = WrappedView.objects.get()
        assert (view.view_count, view.share_count) == (1, 1)

    def test_share_needs_post_and_membership(self, client, ready, user, outsider):
        """GET is refused, and people outside the club can't record anything."""
        client.force_login(user)
        assert client.get(_shares_url(ready)).status_code == HTTPStatus.METHOD_NOT_ALLOWED

        client.force_login(outsider)
        client.post(_shares_url(ready))

        assert not WrappedView.objects.exists()

    def test_share_buttons_post_the_tap(self, client, ready, user):
        """Each Share button sends its tap to the shares URL with the CSRF token."""
        client.force_login(user)

        content = client.get(_recap_url(ready)).content.decode()

        assert f"@post('{_shares_url(ready)}'" in content
        assert "X-CSRFToken" in content

    def test_recap_labels_its_analytics_events(self, client, ready, user):
        """The recap carries its club and year, and each Share button its card, for the PostHog share events."""
        client.force_login(user)

        content = client.get(_recap_url(ready)).content.decode()

        assert f'data-wrapped-club-id="{ready.id}"' in content
        assert f'data-wrapped-year="{YEAR}"' in content
        assert 'data-share-card="club"' in content
        assert "wrapped-share.js" in content


@pytest.mark.smoke
class TestWrappedViewsCommand:
    """wrapped_views lists who has opened each club's recap and who hasn't."""

    def test_lists_opened_and_not_yet(self, ready, user, other_user):
        """Members who opened it get a row; the rest are listed as not yet."""
        WrappedView.objects.record_view(ready, user, YEAR)
        WrappedView.objects.record_view(ready, user, YEAR)
        WrappedView.objects.record_share(ready, user, YEAR)

        out = _run()

        assert f"{YEAR} Wrapped: 1 club(s)" in out
        assert ready.name in out
        assert "Opened: 1 of 2 member(s)" in out
        row = next(line for line in out.splitlines() if line.strip().startswith(user.username))
        assert row.split()[-2:] == ["2", "1"]
        assert f"Not yet: {other_user.username}" in out
        assert "Total: 1 of 2 member(s)" in out

    def test_everyone_looked(self, ready, user, other_user):
        """When every member opened it, it says so."""
        for member in (user, other_user):
            WrappedView.objects.record_view(ready, member, YEAR)

        assert "nobody, everyone has looked" in _run()

    def test_clubs_without_a_recap_are_left_out(self, book_club, user):
        """A club that finished no book this year and has no views isn't listed."""
        out = _run()

        assert book_club.name not in out
        assert "0 club(s)" in out

    def test_other_year_and_club_filter(self, ready, user):
        """--year picks another season, and --club narrows to one club."""
        WrappedView.objects.record_view(ready, user, YEAR - 1)

        assert "Opened: 0 of" in _run("--club", str(ready.id))
        assert "Opened: 1 of" in _run("--year", str(YEAR - 1))

    def test_viewers_who_are_not_members_are_listed_apart(self, ready, outsider):
        """Someone who opened it but isn't a member now shows in their own list."""
        WrappedView.objects.record_view(ready, outsider, YEAR)

        out = _run()

        assert "aren't members now" in out
        assert outsider.username in out

    def test_unknown_club(self, ready):
        """A club id that doesn't exist is an error, not an empty report."""
        with pytest.raises(CommandError):
            _run("--club", "00000000-0000-0000-0000-000000000000")
