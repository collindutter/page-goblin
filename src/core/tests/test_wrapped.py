"""Tests for PageGoblin Wrapped, the club's year in review (#288)."""

import io
from datetime import date, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Book,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubPoll,
    BookClubPollOption,
    BookClubRating,
    Meeting,
    UserSticker,
)
from core.services.wrapped import (
    CRITIC_FAN,
    CRITIC_STEADY,
    CRITIC_TOUGH,
    critic_title,
    default_wrapped_year,
    is_wrapped_season,
)
from core.stickers import FIRST_RATING, streak_slug

if TYPE_CHECKING:
    from django.http import HttpResponse

User = get_user_model()
FIVE = BookClubRating.RatingScale.FIVE_STAR
TEN = BookClubRating.RatingScale.TEN_POINT
YEAR = 2026


def _at(month: int, day: int = 15, year: int = YEAR) -> datetime:
    """Return a noon timestamp in the site's time zone."""
    return timezone.make_aware(datetime(year, month, day, 12, 0))  # noqa: DTZ001


def _finish(
    book_club, book, set_by, *, started=None, finished=None, suggested_by=None, poll=None
) -> BookClubCurrentBookHistory:
    """Record a closed reading period for a book."""
    entry = BookClubCurrentBookHistory.objects.create(
        book_club=book_club,
        book=book,
        set_by_user=set_by,
        suggested_by_user=suggested_by,
        set_from_poll=poll,
        closed_at=finished or _at(6),
    )
    # set_at is auto_now_add, so move it afterwards
    BookClubCurrentBookHistory.objects.filter(pk=entry.pk).update(
        set_at=started or (entry.closed_at - timedelta(days=30))
    )
    entry.refresh_from_db()
    return entry


def _rate(book_club, book, user, value, scale=FIVE, progress=None) -> BookClubRating:
    """Store a rating row directly (no sticker side effects)."""
    return BookClubRating.objects.create(
        book_club=book_club,
        book=book,
        rated_by_user=user,
        rating=value,
        rating_scale=scale,
        reading_progress=progress,
    )


def _book(title: str, pages: int | None = None) -> Book:
    return Book.objects.create(title=title, author="Author", page_count=pages)


@pytest.fixture
def third_user(db, book_club, user):
    """A third member, so group comparisons have something to compare."""
    member = User.objects.create_user(username="thirduser", email="third@example.com", password="testpass123")
    book_club.add_member(user=member, added_by_user=user)
    return member


@pytest.fixture
def trio(user, other_user, other_membership, third_user, book_club_config):
    """The three club members, with a 5-star club."""
    return user, other_user, third_user


# ============================================================================
# Season and year
# ============================================================================


@pytest.mark.smoke
class TestSeason:
    """The recap shows last year in January and is promoted in December and January."""

    @pytest.mark.parametrize(
        ("today", "expected"),
        [(date(2027, 1, 5), 2026), (date(2026, 12, 1), 2026), (date(2026, 6, 1), 2026), (date(2026, 2, 1), 2026)],
    )
    def test_default_year(self, today, expected):
        """Default year."""
        assert default_wrapped_year(today) == expected

    @pytest.mark.parametrize(
        ("today", "expected"),
        [(date(2026, 12, 1), True), (date(2027, 1, 31), True), (date(2026, 11, 30), False), (date(2027, 2, 1), False)],
    )
    def test_season(self, today, expected):
        """Season."""
        assert is_wrapped_season(today) is expected

    @pytest.mark.parametrize(
        ("offset", "rating_max", "title"),
        [
            (-0.25, 5, CRITIC_TOUGH),
            (-0.24, 5, CRITIC_STEADY),
            (0.24, 5, CRITIC_STEADY),
            (0.25, 5, CRITIC_FAN),
            (-0.4, 10, CRITIC_STEADY),
            (-0.5, 10, CRITIC_TOUGH),
        ],
    )
    def test_critic_title_threshold_scales_with_rating_scale(self, offset, rating_max, title):
        """The harsh/kind line is a quarter star on 5 stars and half a point on 10."""
        assert critic_title(offset, rating_max) == title


# ============================================================================
# Books and pages
# ============================================================================


@pytest.mark.smoke
class TestBooksAndPages:
    """Which books count toward a year, and how pages add up."""

    def test_no_books_finished_that_year(self, book_club, user, book_club_config):
        """No books finished that year."""
        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.has_data is False
        assert wrapped.slides == ["empty"]
        assert book_club.has_wrapped(YEAR) is False

    def test_only_books_finished_that_year_count_oldest_first(self, book_club, user, book_club_config):
        """Only books finished that year count oldest first."""
        last_year = _book("Last Year")
        spring = _book("Spring")
        autumn = _book("Autumn")
        still_reading = _book("Still Reading")
        _finish(book_club, last_year, user, finished=_at(12, 20, YEAR - 1))
        _finish(book_club, autumn, user, finished=_at(10))
        _finish(book_club, spring, user, finished=_at(4))
        BookClubCurrentBookHistory.objects.create(book_club=book_club, book=still_reading, set_by_user=user)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert [b.book.title for b in wrapped.books] == ["Spring", "Autumn"]
        assert book_club.has_wrapped(YEAR) is True
        assert book_club.has_wrapped(YEAR - 1) is True

    def test_book_read_twice_in_a_year_counts_once_with_latest_finish(self, book_club, user, book_club_config):
        """Book read twice in a year counts once with latest finish."""
        reread = _book("Reread")
        _finish(book_club, reread, user, finished=_at(2))
        _finish(book_club, reread, user, finished=_at(9))

        wrapped = book_club.get_wrapped(YEAR, user)

        assert len(wrapped.books) == 1
        assert wrapped.books[0].finished_at == _at(9)

    def test_pages_full_when_rated_partial_when_only_progress(self, book_club, trio):
        """Pages full when rated partial when only progress."""
        user, other_user, third_user = trio
        long_book = _book("Long", pages=400)
        short_book = _book("Short", pages=200)
        no_pages = _book("Unknown")
        for b in (long_book, short_book, no_pages):
            _finish(book_club, b, user)
        _rate(book_club, long_book, user, 4.0)
        _rate(book_club, short_book, user, 3.0)
        _rate(book_club, no_pages, user, 3.0)
        _rate(book_club, long_book, other_user, None, progress=25)  # read a quarter, didn't rate
        _rate(book_club, short_book, third_user, None)  # "didn't read" row

        wrapped = book_club.get_wrapped(YEAR, user)

        readers = {r.user: r for r in wrapped.readers}
        assert readers[user].pages_read == 600
        assert readers[user].books_read == 3
        assert readers[other_user].pages_read == 100
        assert readers[other_user].books_read == 0
        assert third_user not in readers
        assert wrapped.club_pages_read == 700
        assert wrapped.book_pages == 600
        assert wrapped.books_missing_pages == 1
        assert wrapped.top_reader.user == user

    @pytest.mark.parametrize(
        ("pages", "display", "taller"),
        [(6000, "1.0 feet", False), (18000, "3.0 feet", True), (1500, "3 inches", False), (300, "1 inch", False)],
    )
    def test_stack_height(self, book_club, user, book_club_config, pages, display, taller):
        """A page is about 0.002 inches thick."""
        big = _book("Big", pages=pages)
        _finish(book_club, big, user)
        _rate(book_club, big, user, 4.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.stack_height_display == display
        assert wrapped.stack_taller_than_goblin is taller

    def test_shelf_heights_scale_with_pages(self, book_club, user, book_club_config):
        """Shelf heights scale with pages."""
        thin, thick, unknown = _book("Thin", 100), _book("Thick", 400), _book("Unknown")
        for b in (thin, thick, unknown):
            _finish(book_club, b, user)

        heights = {b.book.title: h for b, h in book_club.get_wrapped(YEAR, user).shelf}

        assert heights == {"Thin": 66, "Thick": 100, "Unknown": 75}

    def test_reading_days(self, book_club, user, book_club_config):
        """Reading days."""
        quick, slow = _book("Quick"), _book("Slow")
        _finish(book_club, quick, user, started=_at(3, 1), finished=_at(3, 11))
        _finish(book_club, slow, user, started=_at(4, 1), finished=_at(6, 30))

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.longest_read.book == slow
        assert wrapped.longest_read.days_reading == 90
        assert wrapped.quickest_read.book == quick
        assert wrapped.quickest_read.days_reading == 10


# ============================================================================
# Ratings: favorites, divisive, critics, taste twins
# ============================================================================


@pytest.mark.smoke
class TestRatings:
    """Rating-based awards, all on the club's current scale."""

    def test_ratings_normalized_to_club_scale(self, book_club, trio):
        """Ratings normalized to club scale."""
        user, other_user, _ = trio
        b = _book("Mixed scales")
        _finish(book_club, b, user)
        _rate(book_club, b, user, 4.0)  # 4/5
        _rate(book_club, b, other_user, 6.0, scale=TEN)  # 3/5

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.books[0].average == pytest.approx(3.5)
        assert wrapped.rating_max == 5

    def test_ten_point_club_scale(self, book_club, trio, book_club_config):
        """Ten point club scale."""
        user, _, _ = trio
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()  # drop the cached configuration
        b = _book("Ten")
        _finish(book_club, b, user)
        _rate(book_club, b, user, 4.0)  # 8/10

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.rating_max == 10
        assert wrapped.books[0].average == pytest.approx(8.0)

    def test_favorite_least_favorite_and_divisive(self, book_club, trio):
        """Favorite least favorite and divisive."""
        user, other_user, third_user = trio
        loved, meh, split = _book("Loved"), _book("Meh"), _book("Split")
        for b in (loved, meh, split):
            _finish(book_club, b, user)
        for u in trio:
            _rate(book_club, loved, u, 4.5)
            _rate(book_club, meh, u, 2.0)
        _rate(book_club, split, user, 1.0)
        _rate(book_club, split, other_user, 5.0)
        _rate(book_club, split, third_user, 3.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.favorite_book.book == loved
        assert wrapped.least_favorite_book.book == meh
        assert wrapped.most_divisive_book.book == split
        assert wrapped.most_divisive_book.lowest.user == user
        assert wrapped.most_divisive_book.highest.user == other_user
        assert [pct for _, pct in wrapped.most_divisive_book.rating_points] == [20, 60, 100]

    def test_favorite_prefers_books_with_two_ratings(self, book_club, trio):
        """One person's 5 stars shouldn't beat a book the whole club liked."""
        user, other_user, _ = trio
        solo, shared = _book("Solo"), _book("Shared")
        _finish(book_club, solo, user)
        _finish(book_club, shared, user)
        _rate(book_club, solo, user, 5.0)
        _rate(book_club, shared, user, 4.0)
        _rate(book_club, shared, other_user, 4.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.favorite_book.book == shared
        assert wrapped.least_favorite_book is None  # only one book with two ratings
        assert wrapped.most_divisive_book is None  # nobody disagreed

    def test_critic_offsets_compare_each_member_with_everyone_else(self, book_club, trio):
        """Critic offsets compare each member with everyone else."""
        user, other_user, third_user = trio
        first, second = _book("First"), _book("Second")
        _finish(book_club, first, user)
        _finish(book_club, second, user)
        # first: 2, 4, 4  -> user 2-4=-2, other 4-3=+1, third 4-3=+1
        # second: 3, 5, 4 -> user 3-4.5=-1.5, other 5-3.5=+1.5, third 4-4=0
        for b, values in ((first, (2.0, 4.0, 4.0)), (second, (3.0, 5.0, 4.0))):
            for member, value in zip(trio, values, strict=True):
                _rate(book_club, b, member, value)

        wrapped = book_club.get_wrapped(YEAR, other_user)

        offsets = {c.user: c.offset for c in wrapped.critics}
        assert offsets[user] == pytest.approx(-1.75)
        assert offsets[other_user] == pytest.approx(1.25)
        assert offsets[third_user] == pytest.approx(0.5)
        assert [c.user for c in wrapped.critics] == [user, third_user, other_user]
        assert [c.bar_percent for c in wrapped.critics] == [100, 29, 71]
        assert wrapped.harshest_critic.user == user
        assert wrapped.harshest_critic.title == CRITIC_TOUGH
        assert wrapped.biggest_fan.user == other_user
        assert [c.is_viewer for c in wrapped.critics] == [False, False, True]

    def test_critics_need_two_shared_books(self, book_club, trio):
        """Critics need two shared books."""
        user, other_user, third_user = trio
        once, solo = _book("Once"), _book("Solo")
        _finish(book_club, once, user)
        _finish(book_club, solo, user)
        _rate(book_club, once, user, 2.0)
        _rate(book_club, once, other_user, 4.0)
        _rate(book_club, solo, third_user, 5.0)  # nobody else rated it, so it can't be compared

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.critics == []
        assert wrapped.harshest_critic is None
        assert "critics" not in wrapped.slides

    def test_your_year_taste_twin_and_opposite(self, book_club, trio):
        """Your year taste twin and opposite."""
        user, other_user, third_user = trio
        books = [_book(f"Book {i}", pages=100) for i in range(3)]
        for b in books:
            _finish(book_club, b, user)
        # user: 4, 3, 5 / other: 4, 3.5, 5 (close) / third: 1, 1, 2 (far)
        for b, (mine, close, far) in zip(books, ((4.0, 4.0, 1.0), (3.0, 3.5, 1.0), (5.0, 5.0, 2.0)), strict=True):
            _rate(book_club, b, user, mine)
            _rate(book_club, b, other_user, close)
            _rate(book_club, b, third_user, far)

        you = book_club.get_wrapped(YEAR, user).you

        assert you.books_read == 3
        assert you.pages_read == 300
        assert you.average == pytest.approx(4.0)
        assert you.favorite.book == books[2]
        assert you.favorite_rating == 5.0
        assert you.taste_twin.user == other_user
        assert you.taste_twin.average_difference == pytest.approx(1 / 6)
        assert you.taste_twin.shared_books == 3
        assert you.opposite.user == third_user
        assert you.critic is not None

    def test_no_personal_slide_when_viewer_read_nothing(self, book_club, trio):
        """No personal slide when viewer read nothing."""
        user, other_user, _ = trio
        b = _book("Theirs")
        _finish(book_club, b, user)
        _rate(book_club, b, other_user, 4.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.you is None
        assert "you" not in wrapped.slides


# ============================================================================
# Suggesters, meetings and stickers
# ============================================================================


@pytest.mark.smoke
class TestClubLife:
    """Who picked what, meetings held, stickers earned."""

    def test_suggesters_from_polls_and_direct_picks(self, book_club, trio):
        """Suggesters from polls and direct picks."""
        user, other_user, _ = trio
        poll = BookClubPoll.objects.create(
            book_club=book_club,
            owned_by_user=user,
            poll_opens_at=_at(1),
            poll_closes_at=_at(1, 20),
            status=BookClubPoll.Status.CLOSED,
        )
        from_poll, direct, also_direct = _book("From poll"), _book("Direct"), _book("Also direct")
        BookClubPollOption.objects.create(poll=poll, book=from_poll, option_index=1, added_by_user=other_user)
        _finish(book_club, from_poll, user, poll=poll)
        _finish(book_club, direct, user, suggested_by=user)
        _finish(book_club, also_direct, user, suggested_by=user)
        _rate(book_club, from_poll, user, 5.0)
        _rate(book_club, direct, user, 3.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        picks = {s.user: (s.books, s.average) for s in wrapped.suggesters}
        assert picks == {user: (2, 3.0), other_user: (1, 5.0)}
        assert [s.user for s in wrapped.suggesters] == [user, other_user]  # most picks first
        assert wrapped.best_suggester.user == other_user

    def test_meetings_stickers_and_first_to_rate(self, book_club, trio):
        """Meetings stickers and first to rate."""
        user, other_user, _ = trio
        b = _book("Met")
        _finish(book_club, b, user)
        Meeting.objects.create(book_club=book_club, book=b, in_charge_user=user, meeting_at=_at(5))
        Meeting.objects.create(book_club=book_club, book=b, in_charge_user=user, meeting_at=_at(5, 1, YEAR - 1))
        Meeting.objects.create(
            book_club=book_club, book=b, in_charge_user=user, meeting_at=timezone.now() + timedelta(days=60)
        )
        for i, (who, slug) in enumerate(
            [(other_user, FIRST_RATING), (other_user, FIRST_RATING), (user, FIRST_RATING), (user, streak_slug(5))]
        ):
            UserSticker.objects.create(
                user=who, sticker=slug, book_club=book_club, awarded_at=_at(3 + i), dedupe_key=f"test-{i}"
            )
        UserSticker.objects.create(
            user=user, sticker=FIRST_RATING, book_club=book_club, awarded_at=_at(3, 1, YEAR - 1), dedupe_key="old"
        )

        with patch("core.services.wrapped.timezone.now", return_value=_at(12, 19)):
            wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.meetings_held == 1
        assert wrapped.stickers_earned == 4
        assert wrapped.first_to_rate_leader == (other_user, 2)
        assert "club_life" in wrapped.slides

    def test_slides_in_order_with_everything(self, book_club, trio):
        """Slides in order with everything."""
        user, other_user, _ = trio
        books = [_book(f"Book {i}", pages=200) for i in range(3)]
        for i, b in enumerate(books):
            _finish(book_club, b, user, suggested_by=other_user)
            for member, value in zip(trio, (1.0 + i, 5.0, 3.0), strict=True):
                _rate(book_club, b, member, value)

        assert book_club.get_wrapped(YEAR, user).slides == [
            "intro",
            "books",
            "pages",
            "favorite",
            "least_favorite",
            "divisive",
            "critics",
            "you",
            "suggesters",
            "club_life",
            "outro",
        ]


# ============================================================================
# Views
# ============================================================================


@pytest.mark.smoke
class TestWrappedViews:
    """The recap page, its redirect, and the Overview banner."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    def test_member_sees_recap(self, client, book_club, trio):
        """Member sees recap."""
        user, other_user, _ = trio
        b = _book("Crowd Pleaser", pages=321)
        _finish(book_club, b, user, suggested_by=other_user)
        _rate(book_club, b, user, 4.0)
        _rate(book_club, b, other_user, 5.0)
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        assert "Crowd Pleaser" in content
        assert "pg-wrapped-track" in content
        assert content.count('class="pg-wrapped-slide ') == len(response.context["wrapped"].slides)

    def test_empty_year_renders_empty_slide(self, client, book_club, user, book_club_config):
        """Empty year renders empty slide."""
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        assert response.status_code == HTTPStatus.OK
        assert "Nothing to wrap yet" in response.content.decode()

    def test_future_year_is_404(self, client, book_club, user, book_club_config):
        """Future year is 404."""
        client.force_login(user)
        url = reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": timezone.localdate().year + 1})

        assert client.get(url).status_code == HTTPStatus.NOT_FOUND

    def test_non_member_is_404(self, client, book_club, other_user, book_club_config):
        """Non member is 404."""
        client.force_login(other_user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        assert response.status_code == HTTPStatus.NOT_FOUND

    def test_redirect_goes_to_last_year_in_january(self, client, book_club, user, book_club_config):
        """Redirect goes to last year in january."""
        client.force_login(user)
        with patch("core.services.wrapped.timezone.localdate", return_value=date(2027, 1, 10)):
            response = client.get(reverse("book_club_wrapped_current", kwargs={"book_club_id": book_club.id}))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": 2026})

    @pytest.mark.parametrize(("today", "shown"), [(date(2026, 12, 19), True), (date(2026, 6, 1), False)])
    def test_overview_banner_only_in_season(self, client, book_club, user, book_club_config, today, shown):
        """Overview banner only in season."""
        b = _book("Finished")
        _finish(book_club, b, user)
        client.force_login(user)

        with patch("core.services.wrapped.timezone.localdate", return_value=today):
            response = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))

        assert response.status_code == HTTPStatus.OK
        assert ("pg-wrapped-banner" in response.content.decode()) is shown

    def test_overview_banner_hidden_without_finished_books(self, client, book_club, user, book_club_config):
        """Overview banner hidden without finished books."""
        client.force_login(user)

        with patch("core.services.wrapped.timezone.localdate", return_value=date(2026, 12, 19)):
            response = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))

        assert "pg-wrapped-banner" not in response.content.decode()


@pytest.mark.smoke
class TestWrappedFlag:
    """WRAPPED_ENABLED hides Wrapped from members until launch; staff can still see it."""

    @pytest.fixture
    def finished_book(self, book_club, user, book_club_config):
        """A book the club finished this year, so there's something to show."""
        b = _book("Finished")
        _finish(book_club, b, user)
        return b

    def _get_all(self, client, book_club) -> tuple:
        """Fetch the recap, the redirect and the club page during December."""
        with patch("core.services.wrapped.timezone.localdate", return_value=date(2026, 12, 19)):
            recap = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))
            redirect = client.get(reverse("book_club_wrapped_current", kwargs={"book_club_id": book_club.id}))
            club = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))
        return recap, redirect, club

    def test_flag_defaults_off(self):
        """Wrapped stays hidden unless the deployment turns it on."""
        from django.conf import settings  # noqa: PLC0415

        assert settings.WRAPPED_ENABLED is False

    def test_off_hides_everything_from_members(self, client, settings, book_club, user, finished_book):
        """With the flag off, a member gets 404s and no banner."""
        settings.WRAPPED_ENABLED = False
        client.force_login(user)

        recap, redirect, club = self._get_all(client, book_club)

        assert recap.status_code == HTTPStatus.NOT_FOUND
        assert redirect.status_code == HTTPStatus.NOT_FOUND
        assert club.status_code == HTTPStatus.OK
        assert "pg-wrapped-banner" not in club.content.decode()

    @pytest.mark.parametrize("role", ["is_staff", "is_superuser"])
    def test_off_still_shows_to_staff(self, client, settings, book_club, user, finished_book, role):
        """Staff and superusers can check Wrapped on production before launch."""
        settings.WRAPPED_ENABLED = False
        setattr(user, role, True)
        user.save()
        client.force_login(user)

        recap, redirect, club = self._get_all(client, book_club)

        assert recap.status_code == HTTPStatus.OK
        assert redirect.status_code == HTTPStatus.FOUND
        assert "pg-wrapped-banner" in club.content.decode()

    def test_on_shows_to_members(self, client, settings, book_club, user, finished_book):
        """With the flag on, every member sees it."""
        settings.WRAPPED_ENABLED = True
        client.force_login(user)

        recap, redirect, club = self._get_all(client, book_club)

        assert recap.status_code == HTTPStatus.OK
        assert redirect.status_code == HTTPStatus.FOUND
        assert "pg-wrapped-banner" in club.content.decode()

    def test_staff_still_needs_membership(self, client, settings, book_club, other_user, book_club_config):
        """The flag never lets anyone see a club they aren't in."""
        settings.WRAPPED_ENABLED = False
        other_user.is_staff = True
        other_user.save()
        client.force_login(other_user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.smoke
class TestWrappedSharePictures:
    """Story-sized share pictures for the club and for each member (#557)."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    @pytest.fixture
    def year_of_books(self, book_club, trio) -> list[Book]:
        """Three finished books, rated by two members."""
        user, other_user, _ = trio
        books = []
        for i in range(3):
            b = _book(f"A Very Long Book Title Number {i} That Needs Wrapping Onto Lines", pages=300)
            _finish(book_club, b, user)
            _rate(book_club, b, user, 4.0)
            _rate(book_club, b, other_user, 2.5 + i)
            books.append(b)
        return books

    def _get(self, client, book_club, kind: str, year: int = YEAR) -> "HttpResponse":  # noqa: UP037
        """Fetch one share picture."""
        url = reverse("book_club_wrapped_share", kwargs={"book_club_id": book_club.id, "year": year, "kind": kind})
        return client.get(url)

    @pytest.mark.parametrize("kind", ["club", "you"])
    def test_returns_story_sized_png(self, client, book_club, user, year_of_books, kind):
        """Each card is a 1080x1920 PNG with a file name for saving."""
        from PIL import Image  # noqa: PLC0415

        client.force_login(user)

        response = self._get(client, book_club, kind)

        assert response.status_code == HTTPStatus.OK
        assert response["Content-Type"] == "image/png"
        assert f"pagegoblin-wrapped-{YEAR}-{kind}.png" in response["Content-Disposition"]
        assert "private" in response["Cache-Control"]
        image = Image.open(io.BytesIO(response.content))
        assert image.size == (1080, 1920)

    def test_unknown_card_is_404(self, client, book_club, user, year_of_books):
        """Only the club and you cards exist."""
        client.force_login(user)

        assert self._get(client, book_club, "everyone").status_code == HTTPStatus.NOT_FOUND

    def test_you_card_is_404_when_viewer_read_nothing(self, client, book_club, trio, year_of_books):
        """No personal card for someone with no year in the club; the club card still works."""
        _, _, third_user = trio
        client.force_login(third_user)

        assert self._get(client, book_club, "you").status_code == HTTPStatus.NOT_FOUND
        assert self._get(client, book_club, "club").status_code == HTTPStatus.OK

    def test_empty_year_is_404(self, client, book_club, user, book_club_config):
        """Nothing to share before the club finishes a book."""
        client.force_login(user)

        assert self._get(client, book_club, "club").status_code == HTTPStatus.NOT_FOUND

    def test_hidden_by_flag_and_membership(self, client, settings, book_club, other_user, user, year_of_books):
        """Same rules as the recap: members only, and only once the flag is on (staff before that)."""
        client.force_login(user)
        settings.WRAPPED_ENABLED = False
        assert self._get(client, book_club, "club").status_code == HTTPStatus.NOT_FOUND
        user.is_staff = True
        user.save()
        assert self._get(client, book_club, "club").status_code == HTTPStatus.OK

        outsider = User.objects.create_user(username="outsider", password="testpass123")
        client.force_login(outsider)
        settings.WRAPPED_ENABLED = True
        assert self._get(client, book_club, "club").status_code == HTTPStatus.NOT_FOUND

    def test_pictures_leave_out_other_members_names(self, book_club, trio, year_of_books):
        """The cards are drawn only from the club, the books and the viewer's own numbers."""
        from core.services import wrapped_share  # noqa: PLC0415

        user, other_user, _ = trio
        drawn: list[str] = []
        original = wrapped_share.Card.text

        def spy(card, text, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
            drawn.append(text)
            return original(card, text, *args, **kwargs)

        wrapped = book_club.get_wrapped(YEAR, user)
        with patch.object(wrapped_share.Card, "text", spy):
            wrapped_share.render_card(wrapped, "club", user.username)
            wrapped_share.render_card(wrapped, "you", user.username)

        assert all(other_user.username not in text for text in drawn)
        assert user.username in drawn  # the "you" card names the person sharing it

    def test_long_titles_wrap_and_end_with_ellipsis(self):
        """Titles too long for two lines are cut with an ellipsis, never drawn off the edge."""
        from core.services.wrapped_share import CONTENT_WIDTH, serif, wrap_text  # noqa: PLC0415

        font = serif(68, 700)
        lines = wrap_text("The " + "Extraordinarily " * 12 + "Long Book", font, CONTENT_WIDTH, 2)

        assert len(lines) == 2
        assert lines[-1].endswith("…")
        assert all(font.getlength(line) <= CONTENT_WIDTH for line in lines)

    def test_share_buttons_on_your_year_and_outro(self, client, book_club, user, year_of_books):
        """The Your year slide shares your card; the last slide shares the club's."""
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        for kind in ("you", "club"):
            url = reverse("book_club_wrapped_share", kwargs={"book_club_id": book_club.id, "year": YEAR, "kind": kind})
            assert f'data-share-url="{url}"' in content
        assert "Share my year" in content
        assert "Share our year" in content
        assert "wrapped-share.js" in content


@pytest.mark.smoke
class TestBestTasteAndRealNumbers:
    """The best taste list shows ratings, and numbers are real from the first frame (#718)."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    def test_suggesters_ranked_by_club_rating_unrated_last(self, book_club, trio):
        """The list under the award ranks members by how the club rated their picks."""
        user, other_user, third_user = trio
        loved, liked, meh, unrated = _book("Loved"), _book("Liked"), _book("Meh"), _book("Unrated")
        _finish(book_club, loved, user, suggested_by=other_user)
        _finish(book_club, liked, user, suggested_by=user)
        _finish(book_club, meh, user, suggested_by=user)
        _finish(book_club, unrated, user, suggested_by=third_user)
        _rate(book_club, loved, user, 4.5)
        _rate(book_club, liked, user, 4.0)
        _rate(book_club, meh, user, 2.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert [(s.user, s.average) for s in wrapped.suggesters_by_average] == [
            (other_user, 4.5),
            (user, 3.0),
            (third_user, None),
        ]

    def test_best_taste_list_shows_averages_not_pick_counts(self, client, book_club, trio):
        """Each row shows the club's average; the pick count only shows when it's more than one."""
        user, other_user, third_user = trio
        one, two_a, two_b = _book("One"), _book("Two A"), _book("Two B")
        _finish(book_club, one, user, suggested_by=other_user)
        _finish(book_club, two_a, user, suggested_by=third_user)
        _finish(book_club, two_b, user, suggested_by=third_user)
        _rate(book_club, one, user, 4.4)
        _rate(book_club, two_a, user, 3.0)
        _rate(book_club, two_b, user, 4.0)
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        picks = content[content.index('class="pg-wr-picks') :]
        picks = picks[: picks.index("</ul>")]
        assert "4.4/5" in picks
        assert "3.5/5" in picks
        assert "· 2 picks" in picks
        assert "1 pick" not in picks
        assert picks.index(other_user.first_name) < picks.index(third_user.username)  # first name when set
        assert "Their pick averaged" in content

    def test_numbers_are_in_the_page_not_counted_up_from_zero(self, client, book_club, trio):
        """Big numbers are plain text in the HTML, so nothing ever shows a fake 0."""
        user, other_user, _ = trio
        for i in range(3):
            b = _book(f"Book {i}", pages=1234)
            _finish(book_club, b, user)
            _rate(book_club, b, user, 4.0)
            _rate(book_club, b, other_user, 3.0)
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        assert "pg-wr-count" not in content
        assert "7,404" in content  # pages read together: 2 members x 3 books x 1,234
        assert "3,702" in content  # your pages


@pytest.mark.smoke
class TestPageTurnerTiesAndNames:
    """Members tied for most pages are all named, and Wrapped uses first names (#723)."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    def _everyone_reads_everything(self, book_club, readers) -> None:
        for title in ("First", "Second"):
            book = _book(title, pages=300)
            _finish(book_club, book, readers[0])
            for reader in readers:
                _rate(book_club, book, reader, 4.0)

    def test_tie_names_everyone_viewer_first(self, client, book_club, trio):
        """Two members with the same pages are both named, the viewer as "You"."""
        user, other_user, _ = trio
        other_user.first_name = "Chelsea"
        other_user.save()
        self._everyone_reads_everything(book_club, [other_user, user])
        client.force_login(user)

        wrapped = book_club.get_wrapped(YEAR, user)
        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        assert [r.user for r in wrapped.top_readers] == [user, other_user]
        assert wrapped.page_turner_names == "You and Chelsea"
        content = response.content.decode()
        assert "Page-turners of the year" in content
        assert "You and Chelsea, tied with 600 pages each" in content

    def test_tie_seen_by_someone_else(self, book_club, trio):
        """A member outside the tie sees both names, alphabetically."""
        user, other_user, third_user = trio
        user.first_name, other_user.first_name = "Ethan", "Chelsea"
        user.save()
        other_user.save()
        self._everyone_reads_everything(book_club, [user, other_user])

        wrapped = book_club.get_wrapped(YEAR, third_user)

        assert wrapped.page_turner_names == "Chelsea and Ethan"

    def test_big_tie_gives_a_count(self, book_club, trio):
        """When more than three tie, the line says how many instead of listing names."""
        user, other_user, third_user = trio
        extra = [User.objects.create_user(username=f"reader{i}", password="testpass123") for i in range(2)]
        for member in extra:
            book_club.add_member(user=member, added_by_user=user)
        self._everyone_reads_everything(book_club, [user, other_user, third_user, *extra])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert len(wrapped.top_readers) == 5
        assert wrapped.page_turner_names == "5 of you"

    def test_single_page_turner(self, client, book_club, trio):
        """No tie: one name and the singular label."""
        user, other_user, _ = trio
        other_user.first_name = "Chelsea"
        other_user.save()
        book = _book("Long", pages=500)
        _finish(book_club, book, user)
        _rate(book_club, book, other_user, 4.0)
        client.force_login(user)

        content = client.get(
            reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})
        ).content.decode()

        assert "Page-turner of the year" in content
        assert "Chelsea, with 500 pages" in content

    def test_names_use_first_name_then_full_name_then_username(self, book_club, trio):
        """First names when unique; full names when two share one; usernames when no name is set."""
        user, other_user, third_user = trio
        user.first_name, user.last_name = "Sam", "Lee"
        other_user.first_name, other_user.last_name = "Sam", "Park"
        user.save()
        other_user.save()
        self._everyone_reads_everything(book_club, [user, other_user, third_user])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.name_for(user) == "Sam Lee"
        assert wrapped.name_for(other_user) == "Sam Park"
        assert wrapped.name_for(third_user) == third_user.username

    def test_slides_show_first_names_not_usernames(self, client, book_club, trio):
        """Other members appear by first name across the slides."""
        user, other_user, _ = trio
        other_user.first_name = "Chelsea"
        other_user.save()
        book = _book("Pick", pages=200)
        _finish(book_club, book, user, suggested_by=other_user)
        _rate(book_club, book, user, 4.0)
        _rate(book_club, book, other_user, 5.0)
        client.force_login(user)

        content = client.get(
            reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})
        ).content.decode()

        assert "Chelsea" in content
        assert f">{other_user.username}<" not in content


class TestSharePicturesAnyLanguageAndFit:
    """Share pictures draw any language, use singular words and always keep the favorite (#734)."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    def _tiles_drawn(self, wrapped, kind: str, name: str = "Test") -> list[tuple[str, str]]:
        """Render a card and return the stat tiles it drew."""
        from core.services import wrapped_share  # noqa: PLC0415

        drawn: list[tuple[str, str]] = []
        original = wrapped_share.Card.tiles

        def spy(card, tiles, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
            drawn[:] = list(tiles)
            return original(card, tiles, *args, **kwargs)

        with patch.object(wrapped_share.Card, "tiles", spy):
            wrapped_share.render_card(wrapped, kind, name)
        return drawn

    @pytest.mark.parametrize(
        "text",
        ["Łódź Żółć", "Příliš žluťoučký kůň", "Kenzaburō Ōe", "Ψυχή και Ἔρως", "Привет", "Tiếng Việt", "📚❤️👩‍👩‍👧"],
    )
    def test_every_character_has_a_glyph(self, text):
        """Polish, Czech, macrons, Greek, Cyrillic, Vietnamese and emoji all have a font to draw them."""
        from core.services.wrapped_share import sans, serif  # noqa: PLC0415

        for face in (serif(68, 700), sans(34, 500)):
            assert all(face.covers(char) for char in text if not char.isspace())
            assert "".join(chunk for chunk, _ in face.runs(text)) == text

    def test_chinese_japanese_and_korean_have_a_glyph(self):
        """With a CJK font installed (the Docker image installs Noto Sans CJK), these draw too."""
        from core.services.wrapped_share import cjk_font_path, serif  # noqa: PLC0415

        if cjk_font_path() is None:
            pytest.skip("no Chinese, Japanese and Korean font on this machine")
        assert all(serif(68, 700).covers(char) for char in "読書会ノルウェイの森李한국어")

    def test_fallback_text_is_not_drawn_as_empty_boxes(self):
        """A Greek title draws with real letters, not the main font's missing-letter box."""
        from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415

        from core.services.wrapped_share import FAMILY_FILES, font_dir, serif  # noqa: PLC0415

        latin_only = ImageFont.truetype(str(font_dir() / FAMILY_FILES["fraunces"][0]), 68)
        tofu, fixed = Image.new("RGB", (600, 120)), Image.new("RGB", (600, 120))
        ImageDraw.Draw(tofu).text((10, 10), "ΨΨ", font=latin_only, fill=(255, 255, 255))
        serif(68).draw(ImageDraw.Draw(fixed), (10, 10), "ΨΨ", (255, 255, 255))

        assert fixed.getbbox() is not None
        assert fixed.tobytes() != tofu.tobytes()

    def test_characters_no_font_has_are_left_out(self):
        """Something none of the fonts can draw is skipped rather than drawn as a box."""
        from core.services.wrapped_share import serif  # noqa: PLC0415

        face = serif(68)

        assert "".join(chunk for chunk, _ in face.runs("Ann\ue000a")) == "Anna"
        assert face.getlength("Ann\ue000a") == face.getlength("Anna")

    def test_singular_labels(self, book_club, trio):
        """One of something reads "1 book", "1 time first to rate", "1 sticker earned"."""
        user, _, _ = trio
        book = _book("One Page", pages=1)
        _finish(book_club, book, user, finished=_at(3))
        _rate(book_club, book, user, 4.0)
        UserSticker.objects.create(
            user=user, book_club=book_club, sticker=FIRST_RATING, awarded_at=_at(3), dedupe_key="first:one"
        )
        wrapped = book_club.get_wrapped(YEAR, user)

        assert self._tiles_drawn(wrapped, "you") == [
            ("1", "book read"),
            ("1", "page"),
            ("4.0", "my average (of 5)"),
            ("1", "time first to rate"),
        ]
        assert self._tiles_drawn(wrapped, "club") == [
            ("1", "book together"),
            ("1", "page read"),
            ("1", "sticker earned"),
        ]

    def test_plural_labels(self, book_club, trio):
        """More than one keeps the plural words."""
        user, _, _ = trio
        for i in range(2):
            book = _book(f"Book {i}", pages=150)
            _finish(book_club, book, user, finished=_at(3 + i))
            _rate(book_club, book, user, 4.0)
            UserSticker.objects.create(
                user=user, book_club=book_club, sticker=FIRST_RATING, awarded_at=_at(3 + i), dedupe_key=f"first:{i}"
            )
        wrapped = book_club.get_wrapped(YEAR, user)

        labels = [label for _, label in self._tiles_drawn(wrapped, "you")]
        assert labels == ["books read", "pages", "my average (of 5)", "times first to rate"]
        assert [label for _, label in self._tiles_drawn(wrapped, "club")] == [
            "books together",
            "pages read",
            "stickers earned",
        ]

    def test_zero_pages_tile_is_hidden(self, book_club, trio):
        """No page counts means no "0 pages" tile, on either card."""
        user, _, _ = trio
        book = _book("No Page Count")
        _finish(book_club, book, user, finished=_at(3))
        _rate(book_club, book, user, 4.0)
        wrapped = book_club.get_wrapped(YEAR, user)

        assert [label for _, label in self._tiles_drawn(wrapped, "you")] == ["book read", "my average (of 5)"]
        assert [label for _, label in self._tiles_drawn(wrapped, "club")] == ["book together"]

    def test_zero_books_tile_is_hidden_for_progress_only_member(self, book_club, trio):
        """Someone who only logged progress gets no "0 books read" tile."""
        user, other_user, _ = trio
        book = _book("Halfway", pages=400)
        _finish(book_club, book, user, finished=_at(3))
        _rate(book_club, book, user, 4.0)
        _rate(book_club, book, other_user, None, progress=50)
        wrapped = book_club.get_wrapped(YEAR, other_user)

        assert wrapped.you is not None
        assert wrapped.you.books_read == 0
        assert self._tiles_drawn(wrapped, "you") == [("200", "pages")]

    def test_favorite_always_fits(self, book_club, trio):
        """A two-line club name, four tiles and a critic badge still leave room for "My favorite"."""
        from core.services import wrapped_share  # noqa: PLC0415

        user, other_user, third_user = trio
        book_club.name = "The Extraordinarily Long-Named Society of Midnight Readers and Tea Drinkers"
        book_club.save()
        for i in range(4):
            book = _book(f"The Remarkably Long Title of Favorite Book Number {i} Of The Year", pages=300)
            _finish(book_club, book, user, finished=_at(2 + i))
            _rate(book_club, book, user, 5.0 - i / 4)
            _rate(book_club, book, other_user, 2.0)
            _rate(book_club, book, third_user, 2.5)
            UserSticker.objects.create(
                user=user, book_club=book_club, sticker=FIRST_RATING, awarded_at=_at(2 + i), dedupe_key=f"first:{i}"
            )
        wrapped = book_club.get_wrapped(YEAR, user)
        you = wrapped.you
        assert you is not None
        assert you.critic is not None
        assert you.favorite is not None

        attempts: list[tuple[int, bool, int]] = []
        original = wrapped_share.draw_you_card

        def spy(wrapped, you, username, squeeze):  # noqa: ANN202
            card, fits = original(wrapped, you, username, squeeze)
            attempts.append((squeeze, fits, card.y))
            return card, fits

        drawn = self._tiles_drawn(wrapped, "you", "Maximiliana-Theodora")
        with patch.object(wrapped_share, "draw_you_card", spy):
            wrapped_share.render_card(wrapped, "you", "Maximiliana-Theodora")

        assert len(drawn) == 4
        assert attempts[0][1] is False  # the roomy layout doesn't fit...
        _, fits, bottom = attempts[-1]
        assert fits  # ...so a tighter one keeps the favorite
        assert bottom <= wrapped_share.SAFE_BOTTOM + 48  # the last block's trailing gap may cross the line

    def test_long_single_word_is_cut_with_ellipsis(self):
        """A title that's one very long word ends with "…" instead of just stopping."""
        from core.services.wrapped_share import serif, wrap_text  # noqa: PLC0415

        font = serif(68, 700)
        lines = wrap_text("Supercalifragilisticexpialidocious and more", font, 500, 2)

        assert lines == [lines[0]]
        assert lines[0].endswith("…")
        assert font.getlength(lines[0]) <= 500

    def test_chinese_japanese_korean_titles_break_between_characters(self):
        """Without spaces to break at, a long CJK title wraps between characters."""
        from core.services.wrapped_share import cjk_font_path, serif, wrap_text  # noqa: PLC0415

        if cjk_font_path() is None:
            pytest.skip("no Chinese, Japanese and Korean font on this machine")
        font = serif(68, 700)
        lines = wrap_text("ノルウェイの森ノルウェイの森ノルウェイの森", font, 500, 2)

        assert len(lines) == 2
        assert lines[0].startswith("ノルウェイ")
        assert lines[-1].endswith("…")

    def test_background_is_drawn_once(self):
        """The blurred background is cached, and each card draws on its own copy."""
        from core.services import wrapped_share  # noqa: PLC0415

        wrapped_share.card_background.cache_clear()
        first = wrapped_share.Card(wrapped_share.INK, blobs=True)
        first.draw.rectangle((0, 0, 500, 500), fill=(255, 0, 0))
        second = wrapped_share.Card(wrapped_share.INK, blobs=True)

        info = wrapped_share.card_background.cache_info()
        assert (info.misses, info.hits) == (1, 1)
        assert second.image.getpixel((10, 10)) != (255, 0, 0)
