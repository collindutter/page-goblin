"""Tests for PageGoblin Wrapped, the club's year in review (#288)."""

import io
import itertools
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubPoll,
    BookClubPollOption,
    BookClubRating,
    Meeting,
    UserSticker,
    WrappedBannerDismissal,
    WrappedView,
)
from core.services.wrapped import (
    CRITIC_FAN,
    CRITIC_STEADY,
    CRITIC_TOUGH,
    can_open_wrapped,
    critic_title,
    default_wrapped_year,
    is_wrapped_season,
    wrapped_closes_on,
)
from core.services.wrapped import wrapped_today as real_wrapped_today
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
        [
            (date(2026, 11, 30), False),
            (date(2026, 12, 1), True),
            (date(2026, 12, 31), True),
            (date(2027, 1, 20), True),
            (date(2027, 1, 21), False),
            (date(2027, 2, 1), False),
            (date(2027, 6, 1), False),
        ],
    )
    def test_season_runs_december_1_through_january_20(self, today, expected):
        """Wrapped opens December 1 and closes for members after January 20."""
        assert is_wrapped_season(today) is expected

    def test_closing_day_follows_the_setting(self, settings):
        """The closing day comes from WRAPPED_CLOSES_ON, so it's one line to change."""
        assert wrapped_closes_on(2026) == date(2027, 1, 20)
        settings.WRAPPED_CLOSES_ON = (1, 31)
        assert wrapped_closes_on(2026) == date(2027, 1, 31)
        assert is_wrapped_season(date(2027, 1, 31)) is True

    @pytest.mark.parametrize(
        ("today", "year", "expected"),
        [
            (date(2026, 12, 20), 2026, True),
            (date(2027, 1, 20), 2026, True),
            (date(2027, 1, 21), 2026, False),
            (date(2026, 12, 20), 2025, False),
            (date(2026, 11, 30), 2026, False),
        ],
    )
    def test_members_open_this_seasons_recap_only(self, settings, user, today, year, expected):
        """Members can open the season's recap while it's open, and nothing else."""
        settings.WRAPPED_ENABLED = True
        assert can_open_wrapped(user, year, today) is expected

    @pytest.mark.parametrize("role", ["is_staff", "is_superuser"])
    def test_staff_can_open_any_year_after_it_closes(self, user, role):
        """Staff can still check a recap after it closes, and older years too."""
        setattr(user, role, True)
        assert can_open_wrapped(user, 2026, date(2027, 3, 1)) is True
        assert can_open_wrapped(user, 2025, date(2026, 12, 20)) is True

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
            "hot_take",  # the other member's lone 5 on Book 0
            "critics",
            "rivalry",
            "persona",
            "you",
            "suggesters",
            "club_life",
            "club_personality",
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

    def test_intro_cuts_a_very_long_club_name(self, client, book_club, user, book_club_config):
        """A very long club name is cut at a word on the intro, so the start hint stays above the nav."""
        book_club.name = "The Seasoned Readers Society of Southeast Portland and Friends Who Love Mysteries"
        book_club.save()
        _finish(book_club, _book("Finished"), user)
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        assert "pg-wr-club-name is-long" in content
        assert "The Seasoned Readers Society of Southeast Portland and…" in content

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
        with patch("core.services.wrapped.wrapped_today", return_value=date(2027, 1, 10)):
            response = client.get(reverse("book_club_wrapped_current", kwargs={"book_club_id": book_club.id}))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": 2026})

    def test_members_lose_it_after_it_closes(self, client, settings, book_club, user, book_club_config):
        """After January 20 a member gets the "closed" page, not the recap; staff can still open it."""
        settings.WRAPPED_ENABLED = True
        _finish(book_club, _book("Finished"), user)
        client.force_login(user)
        url = reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})
        current = reverse("book_club_wrapped_current", kwargs={"book_club_id": book_club.id})

        with patch("core.services.wrapped.wrapped_today", return_value=date(2027, 1, 20)):
            assert "pg-wrapped-track" in client.get(url).content.decode()
        with patch("core.services.wrapped.wrapped_today", return_value=date(2027, 1, 21)):
            for page in (url, current):
                response = client.get(page)
                assert response.status_code == HTTPStatus.OK
                assert response.templates[0].name == "core/book_club_wrapped_closed.html"
                assert "See you in December" in response.content.decode()
            user.is_staff = True
            user.save()
            assert client.get(url).templates[0].name == "core/book_club_wrapped.html"

    def test_old_link_in_season_points_to_this_years_recap(self, client, book_club, user, book_club_config):
        """An old year's link in December says this year's recap is open, with a way back to the club."""
        _finish(book_club, _book("Finished"), user)
        client.force_login(user)

        with patch("core.services.wrapped.wrapped_today", return_value=date(YEAR, 12, 10)):
            response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR - 1}))

        content = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert f"The {YEAR - 1} recap is closed" in content
        assert f"Your club's {YEAR} recap is open now" in content
        assert reverse("book_club_detail", kwargs={"book_club_id": book_club.id}) in content

    def test_closed_pictures_and_hidden_wrapped_still_404(self, client, settings, book_club, user, book_club_config):
        """Share pictures of a closed recap, and Wrapped while its flag is off, stay a plain 404."""
        _finish(book_club, _book("Finished"), user)
        client.force_login(user)
        url = reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})
        picture = reverse(
            "book_club_wrapped_share", kwargs={"book_club_id": book_club.id, "year": YEAR, "kind": "club"}
        )

        with patch("core.services.wrapped.wrapped_today", return_value=date(2027, 2, 1)):
            assert client.get(picture).status_code == HTTPStatus.NOT_FOUND
            settings.WRAPPED_ENABLED = False
            assert client.get(url).status_code == HTTPStatus.NOT_FOUND

    def test_banner_says_when_it_closes(self, client, book_club, user, book_club_config):
        """The club banner says how long the recap stays open."""
        _finish(book_club, _book("Finished"), user)
        client.force_login(user)

        response = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))

        assert "Open until Jan 20" in response.content.decode()

    def test_member_can_hide_the_club_banner(self, client, book_club, trio):
        """The close button hides the club banner for that member only, and records no Wrapped view."""
        user, other_user, _ = trio
        _finish(book_club, _book("Finished"), user)
        detail = reverse("book_club_detail", kwargs={"book_club_id": book_club.id})
        hide = reverse("book_club_wrapped_banner_dismiss", kwargs={"book_club_id": book_club.id, "year": YEAR})
        client.force_login(user)

        assert "pg-wrapped-banner-dismiss" in client.get(detail).content.decode()
        assert client.post(hide).status_code == HTTPStatus.NO_CONTENT
        assert client.post(hide).status_code == HTTPStatus.NO_CONTENT

        assert "pg-wrapped-banner" not in client.get(detail).content.decode()
        assert WrappedBannerDismissal.objects.filter(user=user, book_club=book_club, year=YEAR).count() == 1
        assert not WrappedView.objects.filter(user=user).exists()
        client.force_login(other_user)
        assert "pg-wrapped-banner" in client.get(detail).content.decode()

    def test_hiding_the_club_banner_needs_membership(self, client, book_club, user, other_user, book_club_config):
        """Only a member can hide a club's banner, and only with a POST."""
        hide = reverse("book_club_wrapped_banner_dismiss", kwargs={"book_club_id": book_club.id, "year": YEAR})
        client.force_login(other_user)
        assert client.post(hide).status_code == HTTPStatus.NOT_FOUND
        client.force_login(user)
        assert client.get(hide).status_code == HTTPStatus.METHOD_NOT_ALLOWED

    def test_member_can_hide_the_home_banner(self, client, book_club, user, book_club_config):
        """The home banner's close button hides it for every club it offered, and the club banner too."""
        _finish(book_club, _book("Finished"), user)
        client.force_login(user)

        assert "wrapped-home-heading" in client.get(reverse("index")).content.decode()
        response = client.post(reverse("wrapped_home_banner_dismiss", kwargs={"year": YEAR}))

        assert response.status_code == HTTPStatus.NO_CONTENT
        assert "wrapped-home-heading" not in client.get(reverse("index")).content.decode()
        detail = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()
        assert "pg-wrapped-banner" not in detail

    def test_hidden_banner_comes_back_next_year(self, client, book_club, user, book_club_config):
        """Hiding is for one season: next December's banner shows again."""
        _finish(book_club, _book("This year"), user)
        _finish(book_club, _book("Next year"), user, finished=_at(6, 15, YEAR + 1))
        client.force_login(user)
        client.post(reverse("book_club_wrapped_banner_dismiss", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        with patch("core.services.wrapped.wrapped_today", return_value=date(YEAR + 1, 12, 5)):
            response = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))

        assert "pg-wrapped-banner" in response.content.decode()

    @pytest.mark.parametrize(
        ("today", "shown"),
        [(date(2026, 12, 19), True), (date(2027, 1, 20), True), (date(2027, 1, 21), False), (date(2026, 6, 1), False)],
    )
    def test_overview_banner_only_in_season(self, client, book_club, user, book_club_config, today, shown):
        """Overview banner only in season."""
        b = _book("Finished")
        _finish(book_club, b, user)
        client.force_login(user)

        with patch("core.services.wrapped.wrapped_today", return_value=today):
            response = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))

        assert response.status_code == HTTPStatus.OK
        assert ("pg-wrapped-banner" in response.content.decode()) is shown

    def test_overview_banner_hidden_without_finished_books(self, client, book_club, user, book_club_config):
        """Overview banner hidden without finished books."""
        client.force_login(user)

        with patch("core.services.wrapped.wrapped_today", return_value=date(2026, 12, 19)):
            response = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))

        assert "pg-wrapped-banner" not in response.content.decode()


@pytest.mark.smoke
class TestWrappedOnHome:
    """The home screen has a button for each club whose recap is ready."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        settings.WRAPPED_ENABLED = True

    def _home(self, client, user) -> str:
        client.force_login(user)
        response = client.get(reverse("index"))
        assert response.status_code == HTTPStatus.OK
        return response.content.decode()

    def test_one_club(self, client, book_club, user, book_club_config):
        """One club with a finished book: its name in the title and a single "See the recap" button."""
        _finish(book_club, _book("Finished"), user)

        content = self._home(client, user)

        assert "pg-wrapped-home" in content
        assert f"{book_club.name}&#x27;s {YEAR} is in" in content or f"{book_club.name}'s {YEAR} is in" in content
        assert reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}) in content
        assert "See the recap" in content
        assert "Open until Jan 20" in content

    def test_a_button_per_club_with_a_recap(self, client, book_club, user, book_club_config):
        """Each club that finished a book gets its own button; a club that didn't is left out."""
        _finish(book_club, _book("Finished"), user)
        second = BookClub.objects.create_with_admin(name="Second Club", admin_user=user)
        _finish(second, _book("Also finished"), user)
        quiet = BookClub.objects.create_with_admin(name="Quiet Club", admin_user=user)

        content = self._home(client, user)

        section = content[content.index('class="pg-wrapped-banner pg-wrapped-home"') :]
        section = section[: section.index("</section>")]
        assert section.count('class="pg-wrapped-home-btn"') == 2
        assert "Second Club" in section
        assert "Quiet Club" not in section
        assert str(quiet.id) not in section
        assert f"Your clubs&#x27; {YEAR} is in" in section or f"Your clubs' {YEAR} is in" in section

    def test_hidden_after_it_closes(self, client, book_club, user, book_club_config):
        """After January 20 the home banner goes away."""
        _finish(book_club, _book("Finished"), user)
        with patch("core.services.wrapped.wrapped_today", return_value=date(2027, 1, 21)):
            assert "pg-wrapped-home" not in self._home(client, user)

    def test_hidden_while_the_flag_is_off(self, client, settings, book_club, user, book_club_config):
        """Members don't see it before launch."""
        settings.WRAPPED_ENABLED = False
        _finish(book_club, _book("Finished"), user)

        assert "pg-wrapped-home" not in self._home(client, user)

    def test_hidden_without_finished_books(self, client, book_club, user, book_club_config):
        """No finished book that year, no banner."""
        assert "pg-wrapped-home" not in self._home(client, user)


@pytest.mark.smoke
class TestWrappedFlag:
    """WRAPPED_ENABLED=False hides Wrapped from members; staff can still see it."""

    @pytest.fixture
    def finished_book(self, book_club, user, book_club_config):
        """A book the club finished this year, so there's something to show."""
        b = _book("Finished")
        _finish(book_club, b, user)
        return b

    def _get_all(self, client, book_club) -> tuple:
        """Fetch the recap, the redirect and the club page during December."""
        with patch("core.services.wrapped.wrapped_today", return_value=date(2026, 12, 19)):
            recap = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))
            redirect = client.get(reverse("book_club_wrapped_current", kwargs={"book_club_id": book_club.id}))
            club = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id}))
        return recap, redirect, club

    def test_flag_defaults_on(self):
        """Wrapped launched, so it's on unless the deployment turns it off."""
        from django.conf import settings  # noqa: PLC0415

        assert settings.WRAPPED_ENABLED is True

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
        assert "You and Chelsea</p>" in content
        assert "Tied with 600 pages each" in content

    def test_tie_seen_by_someone_else(self, book_club, trio):
        """A member outside the tie sees both names, alphabetically."""
        user, other_user, third_user = trio
        user.first_name, other_user.first_name = "Ethan", "Chelsea"
        user.save()
        other_user.save()
        self._everyone_reads_everything(book_club, [user, other_user])

        wrapped = book_club.get_wrapped(YEAR, third_user)

        assert wrapped.page_turner_names == "Chelsea and Ethan"

    def test_big_tie_names_three_and_counts_the_rest(self, client, book_club, trio):
        """When more than four tie, the line names three and rolls the rest into "and N others"."""
        user, other_user, third_user = trio
        extra = [User.objects.create_user(username=f"reader{i}", password="testpass123") for i in range(2)]
        for member in extra:
            book_club.add_member(user=member, added_by_user=user)
        self._everyone_reads_everything(book_club, [user, other_user, third_user, *extra])

        wrapped = book_club.get_wrapped(YEAR, user)
        client.force_login(user)
        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        assert len(wrapped.top_readers) == 5
        assert wrapped.page_turner_names == "You, Other, reader0 and 2 others"
        assert "Tied with 600 pages each" in response.content.decode()

    def test_four_way_tie_names_everyone(self, book_club, trio):
        """Up to four tied members are all named, the viewer first."""
        user, other_user, third_user = trio
        extra = User.objects.create_user(username="reader0", password="testpass123")
        book_club.add_member(user=extra, added_by_user=user)
        self._everyone_reads_everything(book_club, [user, other_user, third_user, extra])

        assert book_club.get_wrapped(YEAR, user).page_turner_names == "You, Other, reader0 and thirduser"
        assert book_club.get_wrapped(YEAR, extra).page_turner_names == "You, Other, Test and thirduser"

    def test_six_way_tie_seen_by_someone_else(self, book_club, trio):
        """Someone outside a six-way tie sees three names and "3 others"."""
        user, other_user, _ = trio
        extra = [User.objects.create_user(username=f"reader{i}", password="testpass123") for i in range(4)]
        for member in extra:
            book_club.add_member(user=member, added_by_user=user)
        outsider = User.objects.create_user(username="outsider", password="testpass123")
        book_club.add_member(user=outsider, added_by_user=user)
        self._everyone_reads_everything(book_club, [user, other_user, *extra])

        assert book_club.get_wrapped(YEAR, outsider).page_turner_names.endswith(" and 3 others")
        assert book_club.get_wrapped(YEAR, outsider).page_turner_names.count(",") == 2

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


# ============================================================================
# Navigation (#733)
# ============================================================================


class TestWrappedNavigation:
    """Quick taps and keys each count, Space presses buttons, and focus stays in the recap (#733).

    The behaviour runs in the browser; these check the page carries it. The Playwright check in the
    PR covers it end to end.
    """

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    @pytest.fixture
    def content(self, client, book_club, trio) -> str:
        """The recap page for a year with one book, as its viewer sees it."""
        user, other_user, _ = trio
        book = _book("Pick", pages=200)
        _finish(book_club, book, user, suggested_by=other_user)
        _rate(book_club, book, user, 4.0)
        _rate(book_club, book, other_user, 5.0)
        client.force_login(user)
        return client.get(
            reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})
        ).content.decode()

    def test_taps_keys_and_buttons_move_at_once(self, content):
        """Every way of moving sets the slide straight away, with the track scrolling after it."""
        assert "to: -1}" in content
        assert content.count("$to = $slide = Math.min($slide + 1, $total - 1)") >= 2  # Arrow/Space and Next
        assert content.count("$to = $slide = Math.max($slide - 1, 0)") >= 2  # ArrowLeft and Previous
        assert "back ? Math.max($slide - 1, 0) : Math.min($slide + 1, $total - 1)" in content  # tap zones
        assert 'data-effect="if ($to >= 0) el.scrollTo(' in content
        # The scroll handler only takes over $slide once no tap or key is still scrolling the track.
        assert "if ($to >= 0) { if (Math.abs(at - $to) < 0.02) $to = -1; return } $slide = Math.round(at)" in content
        assert 'data-on:touchmove__passive="' in content

    def test_space_moves_only_when_not_on_a_button(self, content):
        """Space next-slides only when focus isn't on something it would press."""
        assert "evt.target.closest?.('a, button, input, select, textarea, summary, [contenteditable]')" in content
        assert "(evt.key === ' ' && !pressable)" in content
        assert "evt.altKey || evt.ctrlKey || evt.metaKey" in content

    def test_page_behind_and_hidden_slides_cannot_take_focus(self, content):
        """The page under the recap and every slide but the showing one are inert."""
        assert "other.inert = true" in content
        assert "slide.inert = slide !== current" in content
        assert 'id="wrapped-next"' in content

    def test_nav_buttons_stay_focusable_at_the_ends(self, content):
        """Previous and Next are marked unavailable rather than disabled, so focus isn't dropped."""
        assert "data-attr:aria-disabled=" in content
        assert "{disabled:" not in content

    def test_closing_replaces_history(self, content):
        """The X, Escape and "Back to the club" replace the recap in history, so Back doesn't reopen it."""
        assert content.count("location.replace(el.href)") == 2  # X and Back to the club
        assert "location.replace(" in content.split("data-on:keydown__window=", 1)[1].split('"', 2)[1]
        assert "history.replaceState(" in content  # remembers the slide as #slide-N


# ============================================================================
# Fit on small, sideways and crowded screens (#732)
# ============================================================================


class TestCrowdedListsAndFit:
    """Long member lists are trimmed so the slides fit a small phone; the full data stays."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    @pytest.fixture
    def big_club(self, book_club, user, book_club_config) -> list:
        """Twelve members besides the viewer, who all rate the same two books.

        Each member's ratings are spread so the critics list orders them a, b, c, ... and
        the viewer lands in the middle with ratings of 3.
        """
        members = []
        for index in range(12):
            member = User.objects.create_user(username=f"member{index:02d}", email=f"m{index}@example.com")
            book_club.add_member(user=member, added_by_user=user)
            members.append(member)
        books = [_book("First"), _book("Second")]
        for book in books:
            _finish(book_club, book, user)
            _rate(book_club, book, user, 3.0)
            for index, member in enumerate(members):
                # member00..05 rate below the viewer, member06..11 above
                value = 1.0 + index * 0.35 + (0.2 if index >= 6 else 0)
                _rate(book_club, book, member, round(value * 2) / 2)
        return members

    @pytest.fixture
    def finished_book(self, book_club, user, book_club_config) -> Book:
        """A book the club finished this year, so there's something to show."""
        book = _book("Finished")
        _finish(book_club, book, user)
        return book

    def test_short_lists_are_not_crowded(self, book_club, trio):
        """Up to six members, the lists keep their roomy rows."""
        user, other_user, third_user = trio
        book = _book("Shared")
        _finish(book_club, book, user)
        _rate(book_club, book, user, 2.0)
        _rate(book_club, book, other_user, 4.0)
        _rate(book_club, book, third_user, 3.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert not wrapped.critics_crowded
        assert not wrapped.suggesters_crowded

    def test_big_club_shows_every_critic(self, client, book_club, user, big_club):
        """Past six members the list is marked crowded but still shows every member, with no "more" line."""
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        critics = content[content.index('class="pg-wr-critics') :]
        critics = critics[: critics.index("</ul>")]
        assert "pg-wr-critics is-crowded" in critics
        assert critics.count('class="pg-wr-critic ') + critics.count('class="pg-wr-critic"') == 13
        assert critics.count("pg-wr-critic is-you") == 1
        assert "more</li>" not in critics
        # A list too tall for the screen scrolls to your row when the page loads
        assert "data-init=" in critics

    def test_big_club_shows_every_pick(self, client, book_club, user, big_club):
        """The best-taste list shows every member who suggested a book, with your row marked."""
        for index, member in enumerate(big_club):
            book = _book(f"Pick {index}")
            _finish(book_club, book, user, suggested_by=member)
            _rate(book_club, book, user, 1.0 + index * 0.3)
        mine = _book("My pick")
        _finish(book_club, mine, user, suggested_by=user)
        _rate(book_club, mine, big_club[0], 2.6)
        client.force_login(user)

        wrapped = book_club.get_wrapped(YEAR, user)
        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        assert len(wrapped.suggesters) == 13
        assert wrapped.suggesters_crowded
        content = response.content.decode()
        picks = content[content.index('class="pg-wr-picks') :]
        picks = picks[: picks.index("</ul>")]
        assert "pg-wr-picks pg-wr-reveal is-crowded" in picks
        assert picks.count("<li") == 13
        assert picks.count('class="is-you"') == 1
        assert "more</li>" not in picks

    def test_big_shelf_hides_spine_titles_and_shortens_the_stagger(self, client, book_club, user, book_club_config):
        """Past twenty books the shelf is marked crowded and knows its size for the drop-in timing."""
        for index in range(25):
            _finish(book_club, _book(f"Book {index}"), user, finished=_at(1 + index % 12, 1 + index))
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        assert 'class="pg-wr-shelf is-crowded" style="--n: 25"' in content

    def test_small_shelf_keeps_titles(self, client, book_club, user, finished_book):
        """A normal year's shelf isn't marked crowded."""
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        assert 'class="pg-wr-shelf" style="--n: 1"' in content

    def test_long_titles_are_marked_for_smaller_type(self, client, book_club, trio):
        """Book-title headlines over 48 characters get the smaller, clamped style."""
        user, other_user, _ = trio
        long_title = "The Extraordinarily Long and Winding Chronicle of Somebody Important"
        long_book, short_book = _book(long_title), _book("Dune")
        for book, value in ((long_book, 4.5), (short_book, 2.0)):
            _finish(book_club, book, user)
            _rate(book_club, book, user, value)
            _rate(book_club, book, other_user, value)
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        assert f'pg-wr-book-title is-long" style="--d: 3">{long_title}</h2>' in content
        assert 'pg-wr-book-title" style="--d: 3">Dune</h2>' in content

    def test_start_hint_has_touch_and_mouse_wording(self, client, book_club, user, finished_book):
        """The intro's hint carries both wordings; CSS shows the one that fits the device."""
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))

        content = response.content.decode()
        assert "Tap or swipe to start" in content
        assert "Click or press → to start" in content


# ============================================================================
# Fairer awards when ratings tie or barely differ (#730)
# ============================================================================


class TestFairerAwards:
    """Awards only go out for real differences, ties name everyone, and one year for the whole club."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    @staticmethod
    def _page(client, book_club, user, year: int = YEAR) -> str:
        if year != YEAR:  # members only open this season's recap; staff can open older years
            user.is_staff = True
            user.save()
        client.force_login(user)
        url = reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": year})
        return client.get(url).content.decode()

    @staticmethod
    def _rate_all(book_club, book, members, values) -> None:
        for member, value in zip(members, values, strict=True):
            _rate(book_club, book, member, value)

    # --- favorite, least favorite, most divisive -------------------------------

    def test_tie_for_favorite_means_no_least_favorite(self, book_club, trio):
        """Two books with the same average: one favorite, and no "lowest-rated" slide for the other."""
        user, other_user, third_user = trio
        x, y = _book("Book X"), _book("Book Y")
        _finish(book_club, x, user, finished=_at(3))
        _finish(book_club, y, user, finished=_at(5))
        self._rate_all(book_club, x, trio, (4.0, 4.0, 4.0))
        self._rate_all(book_club, y, (user, other_user), (4.0, 4.0))

        wrapped = book_club.get_wrapped(YEAR, third_user)

        assert wrapped.favorite_book.book == x
        assert wrapped.least_favorite_book is None
        assert "favorite" in wrapped.slides
        assert "least_favorite" not in wrapped.slides

    def test_least_favorite_comes_from_the_other_books(self, book_club, trio):
        """With a tie at the top, the least favorite is the lower book, never the favorite."""
        user, _, _ = trio
        top_a, top_b, low = _book("Top A"), _book("Top B"), _book("Low")
        for book, value in ((top_a, 4.0), (top_b, 4.0), (low, 3.0)):
            _finish(book_club, book, user)
            self._rate_all(book_club, book, trio, (value, value, value))

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.favorite_book.book in {top_a, top_b}
        assert wrapped.least_favorite_book.book == low

    def test_single_rated_book_has_no_least_favorite(self, book_club, trio):
        """One rated book is the favorite and nothing else."""
        user, other_user, _ = trio
        only = _book("Only")
        _finish(book_club, only, user)
        self._rate_all(book_club, only, (user, other_user), (2.0, 5.0))

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.favorite_book.book == only
        assert wrapped.least_favorite_book is None

    @pytest.mark.parametrize(
        ("low", "high", "divisive"),
        [(4.5, 5.0, False), (3.6, 5.0, False), (3.5, 5.0, True), (1.0, 5.0, True)],
    )
    def test_divisive_needs_a_real_gap_on_five_stars(self, book_club, trio, low, high, divisive):
        """Most divisive needs at least 1.5 stars between the highest and lowest rating."""
        user, other_user, _ = trio
        book = _book("Maybe split")
        _finish(book_club, book, user)
        self._rate_all(book_club, book, (user, other_user), (low, high))

        wrapped = book_club.get_wrapped(YEAR, user)

        assert (wrapped.most_divisive_book is not None) is divisive
        assert ("divisive" in wrapped.slides) is divisive

    @pytest.mark.parametrize(("low", "divisive"), [(7.5, False), (7.0, True)])
    def test_divisive_gap_scales_with_ten_point_clubs(self, book_club, trio, book_club_config, low, divisive):
        """On a 10-point scale the gap is 3 points."""
        user, other_user, _ = trio
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()
        book = _book("Ten split")
        _finish(book_club, book, user)
        _rate(book_club, book, user, low, scale=TEN)
        _rate(book_club, book, other_user, 10.0, scale=TEN)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert (wrapped.most_divisive_book is not None) is divisive

    def test_divisive_prefers_a_book_without_another_award(self, book_club, trio):
        """When the favorite is also the most split, a different split book gets the divisive slide."""
        user, _, _ = trio
        loved, meh, split = _book("Loved"), _book("Meh"), _book("Split")
        for book in (loved, meh, split):
            _finish(book_club, book, user)
        self._rate_all(book_club, loved, trio, (5.0, 5.0, 2.5))  # widest spread, but the favorite
        self._rate_all(book_club, meh, trio, (2.0, 2.0, 2.0))
        self._rate_all(book_club, split, trio, (4.0, 2.5, 3.0))  # 1.5 apart: still a real split

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.favorite_book.book == loved
        assert wrapped.least_favorite_book.book == meh
        assert wrapped.most_divisive_book.book == split

    def test_divisive_can_still_be_the_favorite_when_nothing_else_qualifies(self, book_club, trio):
        """If only the favorite was split, it still gets the divisive slide."""
        user, _, _ = trio
        loved, meh = _book("Loved"), _book("Meh")
        for book in (loved, meh):
            _finish(book_club, book, user)
        self._rate_all(book_club, loved, trio, (5.0, 5.0, 2.5))
        self._rate_all(book_club, meh, trio, (2.0, 2.0, 2.5))

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.most_divisive_book.book == loved

    # --- critics ---------------------------------------------------------------

    def test_nobody_crowned_when_everyone_is_right_on_the_pulse(self, client, book_club, trio):
        """Tiny gaps don't make a toughest critic or a biggest fan."""
        user, other_user, third_user = trio
        for i in range(2):
            book = _book(f"Agreed {i}")
            _finish(book_club, book, user)
            self._rate_all(book_club, book, trio, (4.0, 4.0, 4.1))

        wrapped = book_club.get_wrapped(YEAR, user)
        content = self._page(client, book_club, user)

        assert {c.title for c in wrapped.critics} == {CRITIC_STEADY}
        assert wrapped.harshest_critic is None
        assert wrapped.biggest_fan is None
        assert "Nobody. You're a remarkably agreeable bunch." in content
        assert "biggest fan?" not in content
        headline = content.split("Who's the toughest critic?")[1].split("</h2>")[0]
        assert other_user.first_name not in headline
        assert third_user.username not in headline

    def test_two_member_club_with_a_small_gap_crowns_nobody(self, book_club, user, other_user, other_membership):
        """In a two-member club every gap mirrors, so a small one used to crown both people."""
        BookClubConfiguration.objects.get_or_create(book_club=book_club)
        for i in range(2):
            book = _book(f"Pair {i}")
            _finish(book_club, book, user)
            self._rate_all(book_club, book, (user, other_user), (4.0, 4.2))

        wrapped = book_club.get_wrapped(YEAR, user)

        assert len(wrapped.critics) == 2
        assert wrapped.harshest_critic is None
        assert wrapped.biggest_fan is None

    def test_fan_without_a_tough_critic(self, client, book_club, trio):
        """A real Hype Goblin is named even when nobody is a Tough Critic, and the copy reads right."""
        user, other_user, third_user = trio
        fourth = User.objects.create_user(username="fourthuser", password="testpass123")
        book_club.add_member(user=fourth, added_by_user=user)
        other_user.first_name = "Chelsea"
        other_user.save()
        members = (user, third_user, fourth, other_user)
        for i in range(2):
            book = _book(f"Hyped {i}")
            _finish(book_club, book, user)
            self._rate_all(book_club, book, members, (4.0, 4.0, 4.0, 4.6))

        wrapped = book_club.get_wrapped(YEAR, user)
        content = self._page(client, book_club, user)

        assert wrapped.harshest_critic is None
        assert wrapped.biggest_fan.user == other_user
        assert "Nobody, really." in content
        assert "But the biggest fan? <strong>Chelsea</strong>" in content

    def test_tough_critic_and_fan_both_named(self, client, book_club, trio):
        """Real titles on both ends keep the original copy."""
        user, other_user, third_user = trio
        other_user.first_name = "Chelsea"
        other_user.save()
        for i in range(2):
            book = _book(f"Mixed {i}")
            _finish(book_club, book, user)
            self._rate_all(book_club, book, (user, other_user, third_user), (2.0, 5.0, 3.5))

        wrapped = book_club.get_wrapped(YEAR, third_user)
        content = self._page(client, book_club, user)

        assert wrapped.harshest_critic.user == user
        assert wrapped.biggest_fan.user == other_user
        assert "It's you." in content
        assert "And the biggest fan? <strong>Chelsea</strong>" in content

    # --- page-turner -----------------------------------------------------------

    def test_page_turner_skips_a_progress_only_reader(self, book_club, trio):
        """The callout stays when the most pages belong to someone who never rated."""
        user, other_user, third_user = trio
        other_user.first_name = "Chelsea"
        other_user.save()
        huge, small = _book("Huge", 1000), _book("Small", 100)
        _finish(book_club, huge, user, finished=_at(3))
        _finish(book_club, small, user, finished=_at(4))
        _rate(book_club, huge, third_user, None, progress=90)  # 900 pages, never rated
        _rate(book_club, small, user, 4.0)
        _rate(book_club, small, other_user, 4.0)

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.readers[0].user == third_user
        assert [r.user for r in wrapped.top_readers] == [user, other_user]
        assert wrapped.page_turner_names == "You and Chelsea"

    # --- ties named ------------------------------------------------------------

    def _tied_picks(self, book_club, trio) -> None:
        user, other_user, _ = trio
        mine, theirs = _book("My pick"), _book("Their pick")
        _finish(book_club, mine, user, suggested_by=user)
        _finish(book_club, theirs, user, suggested_by=other_user)
        self._rate_all(book_club, mine, trio, (4.0, 4.0, 4.0))
        self._rate_all(book_club, theirs, trio, (4.0, 4.0, 4.0))

    def test_best_taste_tie_names_everyone(self, client, book_club, trio):
        """Two members whose picks averaged the same both win best taste."""
        user, other_user, third_user = trio
        user.first_name, other_user.first_name = "Ethan", "Chelsea"
        user.save()
        other_user.save()
        self._tied_picks(book_club, trio)

        wrapped = book_club.get_wrapped(YEAR, user)
        content = self._page(client, book_club, user)

        assert [s.user for s in wrapped.best_suggesters] == [user, other_user]
        assert wrapped.best_taste_names == "You and Chelsea"
        assert ">You and Chelsea</h2>" in content
        assert "A tie! Their picks each averaged <strong>4.0/5</strong>" in content
        assert book_club.get_wrapped(YEAR, third_user).best_taste_names == "Chelsea and Ethan"

    def test_best_taste_single_winner_unchanged(self, client, book_club, trio):
        """A clear winner still gets the singular line."""
        user, other_user, _ = trio
        mine, theirs = _book("My pick"), _book("Their pick")
        _finish(book_club, mine, user, suggested_by=user)
        _finish(book_club, theirs, user, suggested_by=other_user)
        self._rate_all(book_club, mine, trio, (4.0, 4.0, 4.0))
        self._rate_all(book_club, theirs, trio, (3.0, 3.0, 3.0))

        wrapped = book_club.get_wrapped(YEAR, user)
        content = self._page(client, book_club, user)

        assert [s.user for s in wrapped.best_suggesters] == [user]
        assert ">You</h2>" in content
        assert "Your pick averaged <strong>4.0/5</strong>" in content
        assert "A tie!" not in content

    def test_fastest_rater_tie_names_everyone(self, client, book_club, trio):
        """Members tied for most first-to-rate stickers are all named, with plural wording."""
        user, other_user, _ = trio
        other_user.first_name = "Chelsea"
        other_user.save()
        books = [_book(f"Race {i}") for i in range(2)]
        for i, (book, who) in enumerate(zip(books, (user, other_user), strict=True)):
            _finish(book_club, book, user)
            _rate(book_club, book, who, 4.0)
            UserSticker.objects.create(
                user=who, sticker=FIRST_RATING, book_club=book_club, book=book, awarded_at=_at(6), dedupe_key=f"r{i}"
            )

        wrapped = book_club.get_wrapped(YEAR, user)
        content = self._page(client, book_club, user)

        assert wrapped.fastest_raters == [user, other_user]
        assert wrapped.first_to_rate_most == 1
        assert "Fastest raters: <strong>you and Chelsea</strong>, first to rate 1 time each" in content

    def test_fastest_rater_alone(self, client, book_club, trio):
        """One leader keeps the singular line."""
        user, other_user, _ = trio
        other_user.first_name = "Chelsea"
        other_user.save()
        book = _book("Race")
        _finish(book_club, book, user)
        _rate(book_club, book, other_user, 4.0)
        UserSticker.objects.create(
            user=other_user, sticker=FIRST_RATING, book_club=book_club, book=book, awarded_at=_at(6), dedupe_key="r"
        )

        content = self._page(client, book_club, user)

        assert "Fastest rater: <strong>Chelsea</strong>, first to rate 1 time<" in content

    # --- stickers --------------------------------------------------------------

    def test_stickers_only_count_books_in_this_recap(self, book_club, trio):
        """First-to-rate stickers for books outside the recap don't count; streaks count by year."""
        user, other_user, _ = trio
        in_recap, last_year, still_reading = _book("In recap"), _book("Last year"), _book("Still reading")
        _finish(book_club, in_recap, user, finished=_at(6))
        _finish(book_club, last_year, user, finished=_at(11, 1, YEAR - 1))
        _rate(book_club, in_recap, user, 4.0)
        stickers = [
            (user, FIRST_RATING, in_recap, _at(6)),
            (user, FIRST_RATING, last_year, _at(1, 5)),  # earned this year, but the book closed last year
            (user, FIRST_RATING, still_reading, _at(7)),  # not finished, so not in the recap
            (other_user, streak_slug(5), None, _at(8)),
            (other_user, streak_slug(10), None, _at(8, 1, YEAR - 1)),
        ]
        for i, (who, slug, book, when) in enumerate(stickers):
            UserSticker.objects.create(
                user=who, sticker=slug, book_club=book_club, book=book, awarded_at=when, dedupe_key=f"s{i}"
            )

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.stickers_earned == 2
        assert wrapped.first_to_rate_leader == (user, 1)
        assert wrapped.you.first_to_rate == 1
        assert wrapped.you.first_to_rate <= wrapped.you.books_read

    # --- one year for the whole club ------------------------------------------

    def _new_years_eve(self, book_club, user, zone: str | None) -> Book:
        book = _book("New Year's Eve Book", 300)
        if zone is not None:
            Meeting.objects.create(
                book_club=book_club, book=book, in_charge_user=user, meeting_at=_at(12, 20, YEAR - 1), timezone=zone
            )
        # 7 PM Dec 31 in Los Angeles is 3 AM Jan 1 in UTC.
        _finish(book_club, book, user, finished=datetime(YEAR, 1, 1, 3, 0, tzinfo=UTC))
        _rate(book_club, book, user, 4.0)
        return book

    def test_year_follows_the_clubs_meeting_time_zone(self, client, book_club, trio):
        """Every member sees the same recap, whatever their own time zone cookie says."""
        user, _, _ = trio
        self._new_years_eve(book_club, user, "America/Los_Angeles")

        utc_last = self._page(client, book_club, user, YEAR - 1)
        utc_this = self._page(client, book_club, user, YEAR)
        client.cookies["django_timezone"] = "Asia/Tokyo"
        tokyo_last = self._page(client, book_club, user, YEAR - 1)

        assert "New Year&#x27;s Eve Book" in utc_last
        assert "New Year&#x27;s Eve Book" in tokyo_last
        assert "New Year&#x27;s Eve Book" not in utc_this
        assert book_club.has_wrapped(YEAR - 1)
        assert not book_club.has_wrapped(YEAR)

    def test_latest_meeting_sets_the_zone(self, book_club, trio):
        """When meetings used different zones, the most recent one wins."""
        user, _, _ = trio
        book = self._new_years_eve(book_club, user, "America/Los_Angeles")
        Meeting.objects.create(
            book_club=book_club, book=book, in_charge_user=user, meeting_at=_at(3), timezone="Europe/London"
        )

        assert book_club.get_wrapped(YEAR, user).has_data
        assert not book_club.get_wrapped(YEAR - 1, user).has_data

    @pytest.mark.parametrize("zone", [None, "Not/AZone"])
    def test_falls_back_to_the_site_time_zone(self, book_club, trio, zone):
        """No meetings (or an unknown zone) means the site's time zone, which is UTC."""
        user, _, _ = trio
        self._new_years_eve(book_club, user, zone)

        assert book_club.has_wrapped(YEAR)
        assert book_club.get_wrapped(YEAR, user).has_data
        assert not book_club.has_wrapped(YEAR - 1)

    def test_meetings_held_use_the_club_year(self, book_club, trio):
        """A meeting on New Year's Eve evening in the club's zone counts toward that year."""
        user, _, _ = trio
        book = self._new_years_eve(book_club, user, "America/Los_Angeles")
        Meeting.objects.create(
            book_club=book_club,
            book=book,
            in_charge_user=user,
            meeting_at=datetime(YEAR, 1, 1, 4, 0, tzinfo=UTC),
            timezone="America/Los_Angeles",
        )

        assert book_club.get_wrapped(YEAR - 1, user).meetings_held == 2

    # --- small wording ---------------------------------------------------------

    def test_books_slide_names_the_year_and_average_shows_its_scale(self, client, book_club, trio):
        """Past recaps don't say "this year", and your average says what it's out of."""
        user, _, _ = trio
        book = _book("Old favorite", 200)
        _finish(book_club, book, user, finished=_at(6, 15, YEAR - 1))
        _rate(book_club, book, user, 4.0)

        content = self._page(client, book_club, user, YEAR - 1)

        assert f"In {YEAR - 1} you finished" in content
        assert "This year you finished" not in content
        assert "your average (of 5)" in content

    def test_your_year_hides_zero_tiles(self, client, book_club, trio):
        """No "0 books read" tile for a progress-only member, no "0 pages" tile without page counts."""
        user, other_user, _ = trio
        no_pages, with_pages = _book("No page count"), _book("Has pages", 400)
        _finish(book_club, no_pages, user)
        _finish(book_club, with_pages, user)
        _rate(book_club, no_pages, user, 4.0)  # rated, but the book has no page count
        _rate(book_club, with_pages, other_user, None, progress=50)  # progress only

        rated_content = self._page(client, book_club, user)
        progress_content = self._page(client, book_club, other_user)

        assert '<p class="pg-wr-tile-label">book read</p>' in rated_content
        assert '<p class="pg-wr-tile-label">pages</p>' not in rated_content
        assert '<p class="pg-wr-tile-label">pages</p>' in progress_content
        assert "books read</p>" not in progress_content


# ============================================================================
# Divisive slide: every rating visible (#731)
# ============================================================================


class TestDivisiveEveryRating:
    """The divisive slide shows every rating: close ones stack, the viewer says "You", ties are all named."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    def _members(self, book_club, admin, names: list[tuple[str, str]]) -> list:
        """Add members with the given (first, last) names."""
        members = []
        for i, (first, last) in enumerate(names):
            member = User.objects.create_user(
                username=f"member{i}", password="testpass123", first_name=first, last_name=last
            )
            book_club.add_member(user=member, added_by_user=admin)
            members.append(member)
        return members

    def _divisive(self, book_club, ratings: list[tuple]) -> None:
        book = _book("Split", pages=200)
        _finish(book_club, book, ratings[0][0])
        for member, value in ratings:
            _rate(book_club, book, member, value)

    def _url(self, book_club) -> str:
        return reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})

    def test_equal_ratings_share_a_column_with_the_viewer_on_top(self, book_club, trio):
        """Two 4.5s stack in one column instead of drawing over each other; the viewer is the top dot."""
        user, other_user, third_user = trio
        self._divisive(book_club, [(user, 4.5), (other_user, 4.5), (third_user, 1.5)])

        scale = book_club.get_wrapped(YEAR, user).divisive_scale

        assert scale is not None
        assert [len(c.dots) for c in scale.columns] == [1, 2]
        top = scale.columns[1]
        assert top.dots[-1].user == user
        assert top.dots[-1].is_you
        assert top.dots[-1].label == "You"
        assert top.percent == 90
        assert scale.stack_height == 2

    def test_close_ratings_share_a_column_far_ones_do_not(self, book_club, trio):
        """Ratings within a dot's width of each other stack; ones further apart get their own spot."""
        user, other_user, third_user = trio
        self._divisive(book_club, [(user, 1.0), (other_user, 4.6), (third_user, 4.9)])

        scale = book_club.get_wrapped(YEAR, user).divisive_scale

        assert [[d.user for d in c.dots] for c in scale.columns] == [[user], [other_user, third_user]]

    def test_every_rating_is_counted(self, book_club, trio):
        """However the dots group, the slide accounts for every rating."""
        user, *_ = trio
        members = self._members(book_club, user, [(f"Name{i}", "") for i in range(11)])
        self._divisive(book_club, [(user, 0.5), *((m, 5.0 if i % 2 else 1.0) for i, m in enumerate(members))])

        scale = book_club.get_wrapped(YEAR, user).divisive_scale

        assert sum(len(c.dots) for c in scale.columns) == 12
        assert sum(len(c.shown) + c.hidden_count for c in scale.columns) == 12

    def test_ends_stay_on_the_track(self, book_club, trio):
        """A 0 or a top-of-scale rating sits just inside the track instead of hanging past it."""
        user, other_user, _ = trio
        self._divisive(book_club, [(user, 0.0), (other_user, 5.0)])

        scale = book_club.get_wrapped(YEAR, user).divisive_scale

        assert [c.percent for c in scale.columns] == [4, 96]

    def test_columns_never_overlap(self, book_club, trio):
        """Column centers stay at least a dot apart, even with twelve evenly spread ratings."""
        user, *_ = trio
        members = self._members(book_club, user, [(chr(ord("A") + i) + "name", "") for i in range(11)])
        values = [0.5 + 0.4 * i for i in range(12)]
        self._divisive(book_club, list(zip([user, *members], values, strict=True)))

        scale = book_club.get_wrapped(YEAR, user).divisive_scale

        assert scale.small
        centers = [c.percent for c in scale.columns]
        assert all(b - a >= 7 for a, b in itertools.pairwise(centers))

    def test_tall_columns_fold_into_a_count(self, book_club, trio):
        """Past four in one spot the stack shows three dots (the viewer on top) and a "+N" mark."""
        user, *_ = trio
        members = self._members(book_club, user, [(f"Name{i}", "") for i in range(6)])
        self._divisive(book_club, [(user, 5.0), *((m, 5.0) for m in members[:5]), (members[5], 1.0)])

        scale = book_club.get_wrapped(YEAR, user).divisive_scale

        full = scale.columns[-1]
        assert len(full.dots) == 6
        assert len(full.shown) == 3
        assert full.hidden_count == 3
        assert full.shown[-1].user == user
        assert full.height == 4

    def test_clashing_initials_use_two_letters(self, book_club, trio):
        """Members who share an initial get two letters; one with a unique initial keeps one."""
        user, *_ = trio
        joshua, jane, robert = self._members(book_club, user, [("Joshua", "Park"), ("Jane", "Ng"), ("Robert", "")])
        self._divisive(book_club, [(user, 3.0), (joshua, 1.0), (jane, 2.0), (robert, 5.0)])

        scale = book_club.get_wrapped(YEAR, user).divisive_scale
        labels = {d.user: d.label for c in scale.columns for d in c.dots}

        assert labels == {joshua: "Jo", jane: "Ja", robert: "R", user: "You"}

    def test_same_first_two_letters_use_first_and_last_initials(self, book_club, trio):
        """Joshua Park and Joseph Lee both start "Jo", so they show "JP" and "JL"."""
        user, *_ = trio
        joshua, joseph = self._members(book_club, user, [("Joshua", "Park"), ("Joseph", "Lee")])
        self._divisive(book_club, [(user, 3.0), (joshua, 1.0), (joseph, 5.0)])

        scale = book_club.get_wrapped(YEAR, user).divisive_scale
        labels = {d.user: d.label for c in scale.columns for d in c.dots}

        assert labels[joshua] == "JP"
        assert labels[joseph] == "JL"

    def test_ties_at_both_ends_name_everyone(self, client, book_club, trio):
        """5, 2, 5, 2 with the viewer at 5: "Loved it" is "You and Robert", "Hated it" names both others."""
        user, *_ = trio
        joshua, robert, patricia = self._members(book_club, user, [("Joshua", ""), ("Robert", ""), ("Patricia", "")])
        self._divisive(book_club, [(user, 5.0), (joshua, 2.0), (robert, 5.0), (patricia, 2.0)])
        client.force_login(user)

        wrapped = book_club.get_wrapped(YEAR, user)
        content = client.get(self._url(book_club)).content.decode()

        assert wrapped.divisive_high_names == "You and Robert"
        assert wrapped.divisive_low_names == "Joshua and Patricia"
        assert "<span>You and Robert</span>" in content
        assert "<span>Joshua and Patricia</span>" in content
        assert "You: 5.0, Robert: 5.0" not in content  # viewer is last (on top) in its column
        assert "Robert: 5.0, You: 5.0" in content

    def test_big_tie_gives_a_count(self, book_club, trio):
        """When more than three share the top rating, "Loved it" says how many."""
        user, *_ = trio
        members = self._members(book_club, user, [(f"Name{i}", "") for i in range(5)])
        self._divisive(book_club, [(user, 1.0), *((m, 5.0) for m in members)])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.divisive_high_names == "5 of you"
        assert wrapped.divisive_low_names == "You"

    def test_slide_renders_you_and_screen_reader_names(self, client, book_club, trio):
        """The viewer's dot reads "You" and every rating is in the screen-reader text."""
        user, other_user, third_user = trio
        other_user.first_name, third_user.first_name = "Chelsea", "Robert"
        other_user.save()
        third_user.save()
        self._divisive(book_club, [(user, 4.5), (other_user, 4.5), (third_user, 1.5)])
        client.force_login(user)

        content = client.get(self._url(book_club)).content.decode()

        assert '<span class="pg-wr-dot-mark is-you">You</span>' in content
        assert "Robert: 1.5" in content
        assert "Chelsea: 4.5, You: 4.5" in content


# ============================================================================
# Season and default year in the club's time zone (#743)
# ============================================================================


class TestWrappedSeasonInClubTimeZone:
    """The banner, the default year and who can open the recap go by the club's time zone."""

    @pytest.fixture(autouse=True)
    def _real_today(self, monkeypatch, settings) -> None:
        """Use the real "today" (the module pins it) and the launched feature."""
        settings.WRAPPED_ENABLED = True
        monkeypatch.setattr("core.services.wrapped.wrapped_today", real_wrapped_today)

    def _auckland_club(self, book_club, user) -> None:
        """A club that meets in Auckland (UTC+13 in summer) and finished a book this year."""
        book = _book("Finished")
        _finish(book_club, book, user)
        Meeting.objects.create(
            book_club=book_club, book=book, in_charge_user=user, meeting_at=_at(6), timezone="Pacific/Auckland"
        )

    def _overview(self, client, book_club, now: datetime) -> str:
        with patch("django.utils.timezone.now", return_value=now):
            return client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()

    def test_season_opens_on_december_1_in_the_clubs_zone(self, client, book_club, user, book_club_config):
        """Noon Nov 30 in UTC is already Dec 1 in Auckland, so the banner shows for a viewer in UTC."""
        self._auckland_club(book_club, user)
        client.force_login(user)

        assert "pg-wrapped-banner" in self._overview(client, book_club, datetime(YEAR, 11, 30, 12, tzinfo=UTC))
        assert "pg-wrapped-banner" not in self._overview(client, book_club, datetime(YEAR, 11, 30, 10, tzinfo=UTC))

    def test_viewer_zone_does_not_move_the_season(self, client, book_club, user, book_club_config):
        """A viewer whose own zone is still Nov 30 sees the same banner as everyone in the club."""
        self._auckland_club(book_club, user)
        client.force_login(user)
        client.cookies["django_timezone"] = "America/Los_Angeles"

        assert "pg-wrapped-banner" in self._overview(client, book_club, datetime(YEAR, 11, 30, 12, tzinfo=UTC))

    def test_club_without_meetings_uses_the_site_zone(self, client, book_club, user, book_club_config):
        """With no meetings the club runs in the site's zone (UTC), so Nov 30 noon is still closed."""
        _finish(book_club, _book("Finished"), user)
        client.force_login(user)

        assert "pg-wrapped-banner" not in self._overview(client, book_club, datetime(YEAR, 11, 30, 12, tzinfo=UTC))

    def test_recap_closes_after_january_20_in_the_clubs_zone(self, client, book_club, user, book_club_config):
        """11 PM Jan 20 in UTC is Jan 21 in Auckland, so the recap shows the closed page for this club."""
        self._auckland_club(book_club, user)
        client.force_login(user)
        url = reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})

        with patch("django.utils.timezone.now", return_value=datetime(YEAR + 1, 1, 20, 9, tzinfo=UTC)):
            assert client.get(url).templates[0].name == "core/book_club_wrapped.html"
        with patch("django.utils.timezone.now", return_value=datetime(YEAR + 1, 1, 20, 23, tzinfo=UTC)):
            assert client.get(url).templates[0].name == "core/book_club_wrapped_closed.html"

    def test_home_banner_uses_each_clubs_zone(self, client, book_club, user, book_club_config):
        """The home screen lists the club once its own season has started."""
        self._auckland_club(book_club, user)
        client.force_login(user)

        with patch("django.utils.timezone.now", return_value=datetime(YEAR, 11, 30, 12, tzinfo=UTC)):
            content = client.get(reverse("index")).content.decode()

        assert "wrapped-home-heading" in content
