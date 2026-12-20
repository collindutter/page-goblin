"""Tests for Wrapped's club personality slide (#759)."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import BookClubConfiguration, Meeting
from core.services.wrapped_club_personality import (
    BOOKWORM,
    DEBATE,
    FREE_RANGE,
    HIVE,
    HYPE,
    MARATHON,
    MAX_ALSO,
    MAX_CLUB_NAME,
    RIDE_OR_DIE,
    SPEED,
    STEADY,
    TRIBUNAL,
    short_club_name,
)
from core.tests.test_wrapped import FIVE, TEN, YEAR, _at, _book, _finish, _rate

User = get_user_model()

# Two of three members rate each book, a bit apart, at a middling average: no trait at all.
NEUTRAL = (3.0, 3.75, None)


def _member(book_club, admin, name: str, first: str = "") -> User:
    member = User.objects.create_user(username=name, email=f"{name}@example.com", password="x", first_name=first)
    book_club.add_member(user=member, added_by_user=admin)
    return member


def _year(book_club, members, books, *, days: int = 30, scale=FIVE, start: int = 0) -> None:
    """Finish one book per row of ratings (None = that member didn't rate), a month apart."""
    for index, values in enumerate(books, start=start):
        book = _book(f"Book {index + 1}")
        finished = _at(1 + index % 12, 1 + index // 12)
        _finish(book_club, book, members[0], started=finished - timedelta(days=days), finished=finished)
        for member, value in zip(members, values, strict=True):
            if value is not None:
                _rate(book_club, book, member, value, scale=scale)


@pytest.fixture
def members3(user, other_user, other_membership, book_club, book_club_config) -> tuple:
    """Three members of a 5-star club."""
    return user, other_user, _member(book_club, user, "thirduser")


def _ten_point(book_club, config) -> None:
    config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
    config.save()
    book_club.refresh_from_db()


@pytest.mark.smoke
class TestPersonalityTypes:
    """Every personality can come up, each from its own trait."""

    def test_debate_club(self, book_club, members3):
        """Members far apart on the same books make a Debate Club."""
        _year(book_club, members3, [(1.0, 5.0, None), (5.0, 1.5, None), (2.0, 4.5, None)])

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == DEBATE
        assert p.title == "a Debate Club"
        assert p.stat_value == "3.3 stars"
        assert "kept coming back" in p.line

    def test_debate_club_counts_meetings(self, book_club, members3):
        """With two or more meetings, the Debate Club line counts them."""
        user = members3[0]
        _year(book_club, members3, [(1.0, 5.0, None), (5.0, 1.5, None)])
        book = _book("Met")
        for month in (2, 3):
            Meeting.objects.create(book_club=book_club, in_charge_user=user, book=book, meeting_at=_at(month))

        p = book_club.get_wrapped(YEAR, user).club_personality

        assert p.line == "You agreed on almost nothing, and still showed up for 2 meetings."

    def test_hive_mind(self, book_club, members3):
        """Members who rate the same books the same way are a Hive Mind."""
        _year(book_club, members3, [(4.0, 4.0, None), (3.0, 3.0, None)])

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == HIVE
        assert p.stat_value == "0.0 stars"
        assert "every single book" in p.line

    def test_hive_mind_close_but_not_perfect(self, book_club, members3):
        """A small gap is still a Hive Mind, with the "barely disagreed" line."""
        _year(book_club, members3, [(3.0, 3.25, None), (3.5, 3.25, None)])

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == HIVE
        assert "barely disagreed" in p.line

    def test_hype_squad(self, book_club, members3):
        """A high club average is a Hype Squad."""
        _year(book_club, members3, [(4.5, 5.0, None), (4.0, 5.0, None)])

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == HYPE
        assert p.stat_value == "4.6/5"
        assert p.stat_label == "club average rating"

    def test_tribunal(self, book_club, members3):
        """A low club average is the Tribunal."""
        _year(book_club, members3, [(1.5, 2.0, None), (2.5, 2.0, None)])

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == TRIBUNAL
        assert p.title == "the Tribunal"
        assert p.stat_value == "2.0/5"

    def test_ride_or_die(self, book_club, members3):
        """Everyone rating every book is a Ride-or-Die Crew."""
        _year(book_club, members3, [(3.0, 3.5, 4.0), (3.5, 3.0, 4.0)])

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == RIDE_OR_DIE
        assert p.stat_value == "100%"
        assert p.title_words == ["a", "Ride-or-Die", "Crew"]

    def test_free_range(self, book_club, members3):
        """Half the club or fewer rating each book is a Free-Range Flock."""
        user, other_user, third_user = members3
        fourth = _member(book_club, user, "fourth")
        members = (user, other_user, third_user, fourth)
        _year(book_club, members, [(3.0, 3.5, None, None), (None, None, 3.5, 3.0)])

        p = book_club.get_wrapped(YEAR, user).club_personality

        assert p.key == FREE_RANGE
        assert p.stat_value == "50%"

    def test_speed_reading_club(self, book_club, members3):
        """Books finished within three weeks make a Speed-Reading Club."""
        _year(book_club, members3, [NEUTRAL, NEUTRAL], days=10)

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == SPEED
        assert p.stat_value == "10 days"

    def test_marathon_club(self, book_club, members3):
        """Books that stay current eight weeks or more make a Marathon Club."""
        _year(book_club, members3, [NEUTRAL, NEUTRAL], days=90)

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == MARATHON
        assert p.stat_value == "90 days"

    def test_bookworm_colony(self, book_club, members3):
        """A dozen books or more is a Bookworm Colony."""
        _year(book_club, members3, [NEUTRAL] * 12)

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == BOOKWORM
        assert p.stat_value == "12"

    def test_steady_shelf_fallback(self, book_club, members3):
        """A club that clears no bar is a Steady Shelf, and still gets the slide."""
        _year(book_club, members3, [NEUTRAL, NEUTRAL, NEUTRAL])

        wrapped = book_club.get_wrapped(YEAR, members3[0])
        p = wrapped.club_personality

        assert p.key == STEADY
        assert p.title == "a Steady Shelf"
        assert p.stat_value == "3"
        assert p.also == []
        assert wrapped.slides[-2:] == ["club_personality", "outro"]


class TestThresholds:
    """Bars sit at the same share of the scale on 5 stars and 10 points."""

    @pytest.mark.parametrize(("ratings", "key"), [((4.0, 4.0), HYPE), ((3.75, 4.0), STEADY)])
    def test_hype_bar_on_five_stars(self, book_club, members3, ratings, key):
        """A 4.0 average is a Hype Squad; just under it isn't."""
        a, b = ratings
        _year(book_club, members3, [(a, b - 0.5, None), (a, b + 0.5, None)])

        assert book_club.get_wrapped(YEAR, members3[0]).club_personality.key == key

    @pytest.mark.parametrize(("ratings", "key"), [((8.0, 8.0), HYPE), ((7.5, 8.0), STEADY)])
    def test_hype_bar_on_ten_points(self, book_club, members3, book_club_config, ratings, key):
        """An 8.0 average is a Hype Squad on 10 points; 7.75 isn't."""
        _ten_point(book_club, book_club_config)
        a, b = ratings
        _year(book_club, members3, [(a, b - 1.0, None), (a, b + 1.0, None)], scale=TEN)

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == key
        if key == HYPE:
            assert p.stat_value == "8.0/10"

    @pytest.mark.parametrize(("gap", "key"), [(1.0, DEBATE), (0.9, STEADY)])
    def test_debate_bar_on_five_stars(self, book_club, members3, gap, key):
        """A star apart per book is a Debate Club; 0.9 isn't."""
        _year(book_club, members3, [(3.0, 3.0 + gap, None), (3.5, 3.5 - gap, None)])

        assert book_club.get_wrapped(YEAR, members3[0]).club_personality.key == key

    @pytest.mark.parametrize(("gap", "key"), [(2.0, DEBATE), (1.8, STEADY)])
    def test_debate_bar_on_ten_points(self, book_club, members3, book_club_config, gap, key):
        """Two points apart per book is a Debate Club on 10 points; 1.8 isn't."""
        _ten_point(book_club, book_club_config)
        _year(book_club, members3, [(6.0, 6.0 + gap, None), (7.0, 7.0 - gap, None)], scale=TEN)

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == key
        if key == DEBATE:
            assert p.stat_value == "2.0 points"

    @pytest.mark.parametrize(("gap", "key"), [(0.75, HIVE), (0.8, HIVE), (1.0, STEADY)])
    def test_hive_bar_on_ten_points(self, book_club, members3, book_club_config, gap, key):
        """Under 0.8 points apart (inclusive) is a Hive Mind on 10 points."""
        _ten_point(book_club, book_club_config)
        _year(book_club, members3, [(6.0, 6.0 + gap, None), (7.0, 7.0 - gap, None)], scale=TEN)

        assert book_club.get_wrapped(YEAR, members3[0]).club_personality.key == key

    @pytest.mark.parametrize(("days", "key"), [(21, SPEED), (22, STEADY), (55, STEADY), (56, MARATHON)])
    def test_pace_bars(self, book_club, members3, days, key):
        """Three weeks or less is speedy; eight weeks or more is a marathon."""
        _year(book_club, members3, [NEUTRAL, NEUTRAL], days=days)

        assert book_club.get_wrapped(YEAR, members3[0]).club_personality.key == key

    def test_books_logged_after_reading_dont_count_toward_pace(self, book_club, members3):
        """Books set and closed the same day don't make a club look speedy."""
        _year(book_club, members3, [NEUTRAL, NEUTRAL, NEUTRAL], days=0)

        assert book_club.get_wrapped(YEAR, members3[0]).club_personality.key == STEADY

    @pytest.mark.parametrize(("books", "key"), [(11, STEADY), (12, BOOKWORM)])
    def test_bookworm_bar(self, book_club, members3, books, key):
        """Twelve books in a year is the bar."""
        _year(book_club, members3, [NEUTRAL] * books)

        assert book_club.get_wrapped(YEAR, members3[0]).club_personality.key == key


class TestPicking:
    """The strongest trait wins, ties go to a fixed order, and runners-up become chips."""

    def test_strongest_trait_wins_and_runners_up_are_chips(self, book_club, members3):
        """Way past the hype bar beats just past the bookworm bar; bookworm shows as a chip."""
        _year(book_club, members3, [(5.0, 4.5, None)] * 13)

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == HYPE
        assert [t.key for t in p.also] == [BOOKWORM]

    def test_tie_goes_to_rating_traits_first(self, book_club, members3):
        """Full marks on two traits: the Debate Club beats the Ride-or-Die Crew."""
        _year(book_club, members3, [(1.0, 5.0, 3.0), (5.0, 1.0, 3.0)])

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == DEBATE
        assert [t.key for t in p.also] == [RIDE_OR_DIE]

    def test_at_most_two_chips(self, book_club, members3):
        """Four traits at once: one headline and two chips."""
        _year(book_club, members3, [(5.0, 5.0, 5.0)] * 12, days=7)

        p = book_club.get_wrapped(YEAR, members3[0]).club_personality

        assert p.key == HIVE
        assert len(p.also) == MAX_ALSO


class TestWhenHidden:
    """The slide needs at least two rated books."""

    def test_one_rated_book_has_no_personality(self, book_club, members3):
        """One rated book (and one nobody rated) isn't enough."""
        _year(book_club, members3, [(5.0, 5.0, 5.0), (None, None, None)])

        wrapped = book_club.get_wrapped(YEAR, members3[0])

        assert wrapped.club_personality is None
        assert "club_personality" not in wrapped.slides

    def test_no_ratings_at_all(self, book_club, members3):
        """Finished books with no ratings: no personality."""
        _year(book_club, members3, [(None, None, None), (None, None, None)])

        assert book_club.get_wrapped(YEAR, members3[0]).club_personality is None


class TestSmallAndChangingClubs:
    """Two-member clubs, very big clubs and members who left."""

    def test_two_member_club_never_gets_attendance_traits(self, book_club, user, other_user, other_membership):
        """Two people rating every book isn't a Ride-or-Die Crew; they still get a personality."""
        _year(book_club, (user, other_user), [(3.0, 3.75), (3.75, 3.0)])

        p = book_club.get_wrapped(YEAR, user).club_personality

        assert p.key == STEADY

    def test_two_member_hive_mind(self, book_club, user, other_user, other_membership):
        """Two people who always agree are a Hive Mind."""
        _year(book_club, (user, other_user), [(3.0, 3.0), (4.0, 4.0)])

        assert book_club.get_wrapped(YEAR, user).club_personality.key == HIVE

    def test_members_who_left_still_count(self, book_club, members3):
        """A member who left still counts toward how many rated each book and in the gap."""
        user, _, third_user = members3
        _year(book_club, members3, [(3.0, 3.5, 4.0), (3.5, 3.0, 4.0)])
        book_club.memberships.filter(user=third_user).delete()

        wrapped = book_club.get_wrapped(YEAR, user)
        p = wrapped.club_personality

        assert not wrapped.is_current_member(third_user)
        assert p.key == RIDE_OR_DIE
        assert p.stat_value == "100%"

    def test_left_member_makes_the_debate(self, book_club, members3):
        """The disagreement of a member who left still shapes the club's personality."""
        user, _, third_user = members3
        _year(book_club, members3, [(3.0, None, 5.0), (3.5, None, 1.0)])
        book_club.memberships.filter(user=third_user).delete()

        assert book_club.get_wrapped(YEAR, user).club_personality.key == DEBATE

    def test_big_club(self, book_club, user):
        """Fourteen members who all rate every book are a Ride-or-Die Crew."""
        members = [user, *(_member(book_club, user, f"m{i}", f"Member{i}") for i in range(13))]
        _year(book_club, members, [[3.0 + (i % 4) * 0.5 for i in range(14)]] * 3)

        p = book_club.get_wrapped(YEAR, user).club_personality

        assert p.key == RIDE_OR_DIE


class TestClubName:
    """Long club names are cut at a word so "is" always follows."""

    def test_short_name_unchanged(self):
        """Short names stay whole (extra spaces squeezed)."""
        assert short_club_name("  Thursday   Readers ") == "Thursday Readers"

    def test_long_name_cut_at_a_word(self):
        """A long name ends at a whole word with an ellipsis."""
        name = "📚✨ The Extremely Enthusiastic Midnight Snack & Paperback Appreciation Society ✨📚"

        short = short_club_name(name)

        assert short == "📚✨ The Extremely Enthusiastic Midnight Snack & Paperback…"
        assert len(short) <= MAX_CLUB_NAME

    def test_one_long_word(self):
        """A name with no spaces is cut at the limit."""
        assert short_club_name("x" * 80) == "x" * (MAX_CLUB_NAME - 1) + "…"


class TestRenderedSlide:
    """The slide on the page."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        """These tests cover the launched feature."""
        settings.WRAPPED_ENABLED = True

    @staticmethod
    def _page(client, book_club, viewer) -> str:
        client.force_login(viewer)
        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))
        assert response.status_code == HTTPStatus.OK
        return response.content.decode()

    def test_slide_shows_before_the_outro_and_names_nobody(self, client, book_club, members3):
        """The finale names the club and its personality, and no member."""
        user, other_user, third_user = members3
        other_user.first_name = "Chelsea"
        other_user.save()
        _year(book_club, members3, [(1.0, 5.0, None), (5.0, 1.5, None)])

        content = self._page(client, book_club, third_user)
        slide = content.split('class="pg-wr-cp-seal')[1].split("</section>")[0]

        assert f"{book_club.name} is" in content
        assert '<span class="pg-wr-cp-word">Debate</span>' in slide
        assert "3.8 stars" in slide
        assert "Chelsea" not in slide
        assert user.username not in slide
        assert content.index("pg-wr-cp-seal") < content.index("That's a wrap")

    def test_viewer_who_rated_nothing_still_sees_it(self, client, book_club, members3):
        """The slide is about the club, so it shows for a member who rated nothing."""
        _year(book_club, members3, [(4.5, 5.0, None), (5.0, 4.5, None)])

        content = self._page(client, book_club, members3[2])

        assert "Hype" in content
        assert "4.8/5" in content

    def test_chips_render(self, client, book_club, members3):
        """Runner-up traits show as chips."""
        _year(book_club, members3, [(5.0, 4.5, None)] * 13)

        content = self._page(client, book_club, members3[0])

        assert "Also a bit of" in content
        assert "Bookworm Colony" in content

    def test_hidden_without_two_rated_books(self, client, book_club, members3):
        """No slide with one rated book."""
        _year(book_club, members3, [(4.0, 5.0, None)])

        assert "pg-wr-cp-seal" not in self._page(client, book_club, members3[0])
