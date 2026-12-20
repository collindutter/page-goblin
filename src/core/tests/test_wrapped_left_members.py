"""Wrapped never names members who left the club, but their ratings still count (#757)."""

import re
from http import HTTPStatus
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import BookClubConfiguration, BookClubMembership, UserSticker
from core.stickers import FIRST_RATING
from core.tests.test_wrapped import TEN, YEAR, _at, _book, _finish, _rate

User = get_user_model()


@pytest.fixture
def third_user(db, book_club, user):
    """A third member, so group comparisons have something to compare."""
    member = User.objects.create_user(username="thirduser", email="third@example.com", password="testpass123")
    book_club.add_member(user=member, added_by_user=user)
    return member


@pytest.fixture
def trio(user, other_user, other_membership, third_user, book_club_config):
    """The three members who stay, with a 5-star club."""
    return user, other_user, third_user


@pytest.fixture
def leaver(db, book_club, user):
    """A member who rates this year and then leaves the club."""
    member = User.objects.create_user(
        username="leaver", email="leaver@example.com", password="testpass123", first_name="Leona"
    )
    book_club.add_member(user=member, added_by_user=user)
    return member


def _leave(book_club, member) -> None:
    """Leave the club the way the app does."""
    BookClubMembership.objects.get(book_club=book_club, user=member).leave_book_club()


def _stickers(book_club, counts) -> None:
    """Give first-to-rate stickers: ``counts`` is a list of (user, how many)."""
    for who, how_many in counts:
        for i in range(how_many):
            UserSticker.objects.create(
                user=who,
                sticker=FIRST_RATING,
                book_club=book_club,
                awarded_at=_at(3, i + 1),
                dedupe_key=f"first-{who.pk}-{i}",
            )


@pytest.fixture
def leaver_year(book_club, trio, leaver):
    """A year where the member who later leaves would win almost everything.

    Leona rates far below everyone (toughest critic), suggested the best-rated pick
    (best taste), read the most pages (page-turner), rated first most often (fastest
    rater) and gave the divisive book its lowest rating ("Hated it").
    """
    user, other_user, third_user = trio
    a, b, c = _book("Alpha", pages=300), _book("Bravo", pages=200), _book("Charlie", pages=100)
    solo = _book("Solo Read", pages=500)
    _finish(book_club, a, user, suggested_by=leaver, finished=_at(2))
    _finish(book_club, b, user, suggested_by=other_user, finished=_at(4))
    _finish(book_club, c, user, suggested_by=third_user, finished=_at(6))
    _finish(book_club, solo, user, finished=_at(8))
    for book, ratings in (
        (a, (5, 5, 5, 3)),
        (b, (4, 4, 3, 1)),
        (c, (3, 4, 3, 1)),
    ):
        for who, value in zip((user, other_user, third_user, leaver), ratings, strict=True):
            _rate(book_club, book, who, value)
    _rate(book_club, solo, leaver, 4)
    _stickers(book_club, [(leaver, 3), (other_user, 2), (user, 1)])
    return user, other_user, third_user


def _wrapped(book_club, viewer) -> Any:  # noqa: ANN401
    """The recap, loosely typed so tests can reach into optional parts."""
    return book_club.get_wrapped(YEAR, viewer)


class TestBeforeLeaving:
    """The fixture really does crown Leona while she's a member, so the tests below mean something."""

    def test_she_wins_while_a_member(self, book_club, leaver_year, leaver):
        """She wins while a member."""
        user, _, _ = leaver_year
        wrapped = _wrapped(book_club, user)

        assert wrapped.harshest_critic.user == leaver
        assert wrapped.best_suggester.user == leaver
        assert wrapped.top_reader.user == leaver
        assert wrapped.fastest_raters == [leaver]
        assert wrapped.divisive_low_names == "Leona"
        assert wrapped.you.opposite.user == leaver


class TestAfterLeaving:
    """Once she leaves she's never named, and every number that includes her stays the same."""

    def test_averages_and_totals_unchanged(self, book_club, leaver_year, leaver):
        """Averages and totals unchanged."""
        user, _, _ = leaver_year
        before = _wrapped(book_club, user)
        _leave(book_club, leaver)
        after = _wrapped(book_club, user)

        assert [b.average for b in after.books] == [b.average for b in before.books]
        assert after.club_pages_read == before.club_pages_read
        assert after.book_pages == before.book_pages
        assert after.favorite_book.book == before.favorite_book.book
        assert after.least_favorite_book.book == before.least_favorite_book.book
        assert after.most_divisive_book.book == before.most_divisive_book.book
        assert after.you.average == before.you.average
        assert after.member_count == before.member_count - 1

    def test_critics_leave_her_out_but_count_her_ratings(self, book_club, leaver_year, leaver):
        """Critics leave her out but count her ratings."""
        user, _, _ = leaver_year
        before = {c.user.pk: c.offset for c in _wrapped(book_club, user).critics}
        _leave(book_club, leaver)
        wrapped = _wrapped(book_club, user)

        assert leaver not in [c.user for c in wrapped.critics]
        # Everyone else's offset still compares with her ratings.
        assert {c.user.pk: c.offset for c in wrapped.critics} == {
            pk: offset for pk, offset in before.items() if pk != leaver.pk
        }
        # Nobody left is harsher than the group, so there's no toughest critic to crown.
        assert wrapped.harshest_critic is None
        assert wrapped.biggest_fan is not None
        assert wrapped.biggest_fan.user != leaver
        # Bars are sized against the widest offset still on the list.
        assert max(c.bar_percent for c in wrapped.critics) == 100

    def test_next_toughest_current_member_is_crowned(self, book_club, trio, leaver):
        """Next toughest current member is crowned."""
        user, other_user, third_user = trio
        for i, ratings in enumerate(((5, 4, 2, 1), (5, 4, 2, 1), (4, 4, 2, 1))):
            book = _book(f"Book {i}")
            _finish(book_club, book, user, finished=_at(3 + i))
            for who, value in zip((user, other_user, third_user, leaver), ratings, strict=True):
                _rate(book_club, book, who, value)
        _leave(book_club, leaver)

        wrapped = _wrapped(book_club, user)

        assert wrapped.harshest_critic.user == third_user
        assert wrapped.critics_crowded is False

    def test_page_turner_leaves_her_out(self, book_club, leaver_year, leaver):
        """Page-turner leaves her out."""
        user, _, _ = leaver_year
        _leave(book_club, leaver)
        wrapped = _wrapped(book_club, user)

        assert leaver not in [r.user for r in wrapped.top_readers]
        assert len(wrapped.top_readers) == 3
        assert wrapped.page_turner_names == "You, Other and thirduser"
        # Her pages still count toward the club's total.
        assert leaver in [r.user for r in wrapped.readers]

    def test_page_turner_count_leaves_her_out(self, book_club, trio, leaver):
        """A big tie names only the members who are still here."""
        user, other_user, third_user = trio
        fourth = User.objects.create_user(username="fourth", email="fourth@example.com", password="x")
        book_club.add_member(user=fourth, added_by_user=user)
        book = _book("Everyone Read It", pages=250)
        _finish(book_club, book, user)
        for who in (user, other_user, third_user, fourth, leaver):
            _rate(book_club, book, who, 4)

        assert _wrapped(book_club, user).page_turner_names == "You, fourth, Leona and 2 others"
        _leave(book_club, leaver)
        assert _wrapped(book_club, user).page_turner_names == "You, fourth, Other and thirduser"

    def test_best_taste_leaves_her_out(self, book_club, leaver_year, leaver):
        """Best taste leaves her out."""
        user, other_user, _ = leaver_year
        _leave(book_club, leaver)
        wrapped = _wrapped(book_club, user)

        assert wrapped.best_suggester.user == other_user
        assert leaver not in [s.user for s in wrapped.suggesters]
        # Her pick is still her pick on the favorite slide, which isn't an award.
        assert wrapped.favorite_book.suggested_by == leaver

    def test_fastest_rater_leaves_her_out(self, book_club, leaver_year, leaver):
        """Fastest rater leaves her out."""
        user, other_user, _ = leaver_year
        _leave(book_club, leaver)
        wrapped = _wrapped(book_club, user)

        assert wrapped.fastest_raters == [other_user]
        assert wrapped.first_to_rate_leader == (other_user, 2)
        # Every sticker still counts in the club's total.
        assert wrapped.stickers_earned == 6

    def test_no_fastest_rater_when_only_she_rated_first(self, book_club, trio, leaver):
        """No fastest rater when only she rated first."""
        user, _, _ = trio
        book = _book("Quick")
        _finish(book_club, book, user)
        _rate(book_club, book, user, 4)
        _stickers(book_club, [(leaver, 2)])
        _leave(book_club, leaver)

        wrapped = _wrapped(book_club, user)

        assert wrapped.first_to_rate_leader is None
        assert wrapped.stickers_earned == 2

    def test_taste_twin_and_least_alike_leave_her_out(self, book_club, leaver_year, leaver):
        """Taste twin and least alike leave her out."""
        user, other_user, third_user = leaver_year
        _leave(book_club, leaver)
        you = _wrapped(book_club, user).you

        assert you.taste_twin.user == other_user
        assert you.opposite.user == third_user

    def test_taste_twin_skips_her_when_she_was_closest(self, book_club, trio, leaver):
        """Taste twin skips her when she was closest."""
        user, other_user, _ = trio
        for i, (mine, hers, theirs) in enumerate(((4, 4, 2), (3, 3, 5))):
            book = _book(f"Shared {i}")
            _finish(book_club, book, user, finished=_at(3 + i))
            _rate(book_club, book, user, mine)
            _rate(book_club, book, leaver, hers)
            _rate(book_club, book, other_user, theirs)
        assert _wrapped(book_club, user).you.taste_twin.user == leaver

        _leave(book_club, leaver)
        you = _wrapped(book_club, user).you

        assert you.taste_twin.user == other_user
        # One current member to compare with: they're the twin, not also the opposite.
        assert you.opposite is None


class TestDivisive:
    """Every dot stays; "Hated it" and "Loved it" only name members who are still here."""

    def test_former_member_alone_at_an_end(self, book_club, leaver_year, leaver):
        """Former member alone at an end."""
        user, _, _ = leaver_year
        _leave(book_club, leaver)
        wrapped = _wrapped(book_club, user)

        assert wrapped.most_divisive_book.book.title == "Bravo"
        assert wrapped.divisive_low_names == "A former member"
        assert wrapped.most_divisive_book.lowest.value == 1
        assert wrapped.divisive_high_names == "You and Other"
        dots = [d.user for column in wrapped.divisive_scale.columns for d in column.dots]
        assert leaver in dots
        assert len(dots) == 4

    def test_tied_end_names_only_current_members(self, book_club, trio, leaver):
        """Tied end names only current members."""
        user, other_user, third_user = trio
        book = _book("Split")
        _finish(book_club, book, user)
        for who, value in ((user, 5), (other_user, 1), (third_user, 3), (leaver, 1)):
            _rate(book_club, book, who, value)
        _leave(book_club, leaver)

        wrapped = _wrapped(book_club, user)

        assert wrapped.divisive_low_names == "Other"
        assert wrapped.divisive_high_names == "You"

    def test_two_former_members_at_an_end(self, book_club, trio, leaver):
        """Two former members at an end."""
        user, other_user, _ = trio
        second = User.objects.create_user(username="second", email="second@example.com", password="x")
        book_club.add_member(user=second, added_by_user=user)
        book = _book("Split")
        _finish(book_club, book, user)
        for who, value in ((user, 5), (other_user, 4), (leaver, 1), (second, 1)):
            _rate(book_club, book, who, value)
        _leave(book_club, leaver)
        BookClubMembership.objects.get(book_club=book_club, user=second).remove_from_book_club(user)

        wrapped = _wrapped(book_club, user)

        assert wrapped.divisive_low_names == "2 former members"
        assert wrapped.divisive_high_names == "You"


def _flop_year(book_club, trio, leaver, third_rating) -> tuple:
    """A favorite everyone loved and a flop only Leona (and maybe the third member) liked."""
    user, other_user, third_user = trio
    hit, flop = _book("Hit"), _book("Flop")
    _finish(book_club, hit, user, finished=_at(3))
    _finish(book_club, flop, user, finished=_at(5))
    for who in (user, other_user, third_user, leaver):
        _rate(book_club, hit, who, 5)
    for who, value in ((user, 1), (other_user, 1), (third_user, third_rating), (leaver, 5)):
        _rate(book_club, flop, who, value)
    return user, third_user


class TestLeastFavorite:
    """The "At least X liked it" line only names members who are still here."""

    def test_she_was_the_only_fan(self, book_club, trio, leaver):
        """She was the only fan."""
        user, _ = _flop_year(book_club, trio, leaver, third_rating=1)
        assert _wrapped(book_club, user).least_favorite_fan.user == leaver
        _leave(book_club, leaver)

        wrapped = _wrapped(book_club, user)

        assert wrapped.least_favorite_book.book.title == "Flop"
        assert wrapped.least_favorite_fan is None

    def test_next_fan_still_here(self, book_club, trio, leaver):
        """Next fan still here."""
        user, third_user = _flop_year(book_club, trio, leaver, third_rating=3)
        _leave(book_club, leaver)

        fan = _wrapped(book_club, user).least_favorite_fan

        assert fan.user == third_user
        assert fan.value == 3


class TestTenPointClub:
    """A 10-point club works the same way."""

    def test_ten_point_critics(self, book_club, trio, leaver, book_club_config):
        """Ten point critics."""
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()  # drop the cached configuration
        user, other_user, third_user = trio
        for i in range(2):
            book = _book(f"Ten {i}")
            _finish(book_club, book, user, suggested_by=leaver if i == 0 else other_user, finished=_at(3 + i))
            for who, value in ((user, 8), (other_user, 9), (third_user, 7), (leaver, 2)):
                _rate(book_club, book, who, value, scale=TEN)
        _leave(book_club, leaver)

        wrapped = _wrapped(book_club, user)

        assert wrapped.rating_max == 10
        assert leaver not in [c.user for c in wrapped.critics]
        assert wrapped.best_suggester.user == other_user
        assert wrapped.divisive_low_names == "A former member"


def _visible(content: str) -> str:
    """The page as a member reads it, without screen-reader text or the favorite's "Suggested by" fact."""
    content = re.sub(r'<span class="sr-only">.*?</span>', "", content, flags=re.DOTALL)
    return content.replace("Suggested by <strong>Leona</strong>.", "")


@pytest.mark.smoke
class TestRenderedSlides:
    """The page itself never shows her name, except a screen reader's list of every rating."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        settings.WRAPPED_ENABLED = True

    def _page(self, client, book_club, user) -> str:
        client.force_login(user)
        with patch("core.services.wrapped.timezone.now", return_value=_at(12, 19)):
            response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))
        assert response.status_code == HTTPStatus.OK
        return response.content.decode()

    def test_named_while_a_member(self, client, book_club, leaver_year):
        """Named while a member."""
        user, _, _ = leaver_year
        assert "Leona" in self._page(client, book_club, user)

    def test_never_named_after_leaving(self, client, book_club, leaver_year, leaver):
        """Never named after leaving."""
        user, _, _ = leaver_year
        _leave(book_club, leaver)

        content = self._page(client, book_club, user)
        # "Suggested by" on the favorite slide is a fact, not an award, so it stays.
        assert "Suggested by <strong>Leona</strong>." in content
        visible = _visible(content)

        assert "Leona" not in visible
        assert "A former member" in visible
        # The divisive slide still draws her rating as a dot.
        assert "Leona: 1.0" in content
        # The club favorite's average still includes her rating: (5 + 5 + 5 + 3) / 4.
        assert "4.5" in visible

    def test_least_favorite_line_skips_her(self, client, book_club, trio, leaver):
        """Least favorite line skips her."""
        _flop_year(book_club, trio, leaver, third_rating=3)
        user, _, _ = trio
        _leave(book_club, leaver)

        content = self._page(client, book_club, user)

        assert "At least <strong>thirduser</strong> liked it (3.0)." in content

    def test_removed_by_an_admin(self, client, book_club, leaver_year, leaver):
        """Removed by an admin, not left by choice: same rule."""
        user, _, _ = leaver_year
        BookClubMembership.objects.get(book_club=book_club, user=leaver).remove_from_book_club(user)

        assert "Leona" not in _visible(self._page(client, book_club, user))
