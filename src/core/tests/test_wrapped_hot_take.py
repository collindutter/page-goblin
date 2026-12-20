"""Tests for Wrapped's "hot take of the year" slide."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import Book, BookClubConfiguration, BookClubMembership
from core.services.wrapped_hot_take import find_hot_take
from core.tests.test_wrapped import TEN, YEAR, _at, _book, _finish, _rate

User = get_user_model()


def _member(book_club, admin, username: str, first_name: str = "") -> User:
    member = User.objects.create_user(
        username=username, email=f"{username}@example.com", password="testpass123", first_name=first_name
    )
    book_club.add_member(user=member, added_by_user=admin)
    return member


@pytest.fixture
def club(book_club, user, other_user, other_membership, book_club_config):
    """A 5-star club of five: Test (the admin), Other, Chelsea, Ethan and Sam."""
    chelsea = _member(book_club, user, "chelsea", "Chelsea")
    ethan = _member(book_club, user, "ethan", "Ethan")
    sam = _member(book_club, user, "sam", "Sam")
    return [user, other_user, chelsea, ethan, sam]


def _read(book_club, title, members, values, month=6, suggested_by=None, scale=None) -> Book:
    """Finish a book and rate it, one value per member (None skips that member)."""
    book = _book(title)
    _finish(book_club, book, members[0], finished=_at(month), suggested_by=suggested_by)
    for member, value in zip(members, values, strict=True):
        if value is not None:
            if scale is None:
                _rate(book_club, book, member, value)
            else:
                _rate(book_club, book, member, value, scale=scale)
    return book


def _with_split(book_club, members, scale=None) -> None:
    """A wide split that takes the most divisive slot, so it doesn't hide the hot take.

    A loved and a panned book (everyone agrees) take the favorite and least favorite slots,
    so the split is always the most divisive book.
    """
    top, low = (10, 2) if scale == TEN else (5.0, 1.0)
    split = [top, top, low, low, (top + low) / 2, (top + low) / 2][: len(members)]
    _read(book_club, "Split", members, split, month=1, scale=scale)
    _read(book_club, "Loved", members, [top] * len(members), month=2, scale=scale)
    _read(book_club, "Panned", members, [low] * len(members), month=3, scale=scale)


class TestHotTakeRule:
    """Who gets the hot take, and when there isn't one."""

    def test_furthest_lone_rating_wins(self, book_club, club):
        """The rating furthest from everyone else's average wins, high or low."""
        user, _other, chelsea, _ethan, _sam = club
        _with_split(book_club, club)
        _read(book_club, "Mild", club, [3.0, 3.0, 4.5, 3.0, 3.0])  # gap 1.5
        fourth_wing = _read(book_club, "Fourth Wing", club, [4.5, 4.5, 1.0, 4.0, 5.0])  # gap 3.5

        take = book_club.get_wrapped(YEAR, user).hot_take

        assert take.book.book == fourth_wing
        assert take.user == chelsea
        assert take.value == pytest.approx(1.0)
        assert take.others_average == pytest.approx(4.5)
        assert take.others_count == len(club) - 1
        assert take.is_high is False

    @pytest.mark.parametrize(("lone", "shown"), [(4.0, False), (4.5, True)])
    def test_needs_thirty_percent_of_the_scale(self, book_club, club, lone, shown):
        """A take must sit at least 1.5 stars from everyone else's average."""
        user, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Near", club, [3.0, 3.0, 3.0, 3.0, lone])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert (wrapped.hot_take is not None) is shown
        assert ("hot_take" in wrapped.slides) is shown

    def test_needs_three_ratings_on_the_book(self, book_club, club):
        """With two ratings, "everyone else" is one person: no hot take."""
        user, _other, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Pair", club, [5.0, 1.0, None, None, None])

        assert book_club.get_wrapped(YEAR, user).hot_take is None

    def test_two_member_club_has_no_hot_take(self, book_club, user, other_user, other_membership, book_club_config):
        """A club of two never has three ratings on a book."""
        _read(book_club, "Pair", [user, other_user], [5.0, 1.0])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.hot_take is None
        assert "hot_take" not in wrapped.slides

    def test_shared_take_is_a_split_not_a_hot_take(self, book_club, club):
        """Two people who both loved what everyone else panned didn't stand alone."""
        user, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Pair of fans", club, [1.0, 1.0, 1.0, 5.0, 4.5])

        assert book_club.get_wrapped(YEAR, user).hot_take is None

    def test_not_repeated_from_the_divisive_slide(self, book_club, club):
        """When the only hot take is on the most divisive book, there's no slide."""
        user, *_ = club
        only = _read(book_club, "Only drama", club, [4.5, 4.5, 1.0, 4.0, 5.0])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.most_divisive_book.book == only
        assert wrapped.hot_take is None
        assert "hot_take" not in wrapped.slides

    def test_takes_the_next_best_book_when_the_best_is_the_divisive_one(self, book_club, club):
        """The biggest take is on the divisive book, so the next one on another book shows."""
        user, _other, _chelsea, _ethan, sam = club
        divisive = _read(book_club, "Divisive", club, [5.0, 5.0, 0.5, 4.0, 5.0])  # Chelsea gap 4.25
        second = _read(book_club, "Second", club, [2.0, 2.0, 2.0, 2.0, 4.5])  # Sam gap 2.5

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.most_divisive_book.book == divisive
        assert wrapped.hot_take.book.book == second
        assert wrapped.hot_take.user == sam

    def test_member_who_left_is_never_the_take_but_counts_in_the_average(self, book_club, club):
        """Someone who left can't be named, but their rating still counts for everyone else's average."""
        user, _other, _chelsea, _ethan, sam = club
        _with_split(book_club, club)
        _read(book_club, "Left behind", club, [4.5, 4.5, 4.5, 4.5, 0.5])  # Sam's gap 4.0 would win
        book = _read(book_club, "Still here", club, [5.0, 1.0, 1.0, 2.0, 1.0])  # Test: others avg 1.25
        BookClubMembership.objects.filter(book_club=book_club, user=sam).delete()

        take = book_club.get_wrapped(YEAR, user).hot_take

        assert take.user == user
        assert take.book.book == book
        assert take.others_average == pytest.approx(1.25)  # Sam's 1.0 is in it
        assert take.others_count == len(club) - 1

    def test_tie_goes_to_the_book_with_more_ratings(self, book_club, club):
        """Equal gaps: the take on the book more people rated wins."""
        user, _other, _chelsea, _ethan, sam = club
        _with_split(book_club, club)
        _read(book_club, "Few", club, [2.0, 2.0, 5.0, None, None])  # Chelsea gap 3.0, 3 ratings
        many = _read(book_club, "Many", club, [2.0, 2.0, None, 2.0, 5.0])  # Sam gap 3.0, 4 ratings

        take = book_club.get_wrapped(YEAR, user).hot_take

        assert take.book.book == many
        assert take.user == sam  # though Chelsea comes first by name

    def test_tie_on_gap_and_ratings_goes_by_name(self, book_club, club):
        """Same gap on books with the same number of ratings: the first name alphabetically wins."""
        user, _other, chelsea, _ethan, _sam = club
        _with_split(book_club, club)
        _read(book_club, "Sam's", club, [2.0, 2.0, 2.0, 2.0, 5.0])
        chelseas = _read(book_club, "Chelsea's", club, [2.0, 2.0, 5.0, 2.0, 2.0])

        take = book_club.get_wrapped(YEAR, user).hot_take

        assert take.user == chelsea
        assert take.book.book == chelseas

    def test_ten_point_club_needs_three_points(self, book_club, club, book_club_config):
        """On a 10-point scale the gap is in points: 3 points to count."""
        user, *_ = club
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()
        _with_split(book_club, club, scale=TEN)
        _read(book_club, "Close", club, [5, 5, 5, 5, 7.5], scale=TEN)  # 2.5 points: not enough
        far = _read(book_club, "Far", club, [4, 4, 4, 4, 10], scale=TEN)  # 6 points

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.rating_max == 10
        assert wrapped.hot_take.book.book == far
        assert wrapped.hot_take.value == pytest.approx(10)
        assert wrapped.hot_take.others_average == pytest.approx(4)

    def test_same_take_for_every_member(self, book_club, club):
        """Everyone sees the same hot take; only the viewer flag changes."""
        _user, other, chelsea, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Fourth Wing", club, [4.5, 4.5, 1.0, 4.0, 5.0])

        mine = book_club.get_wrapped(YEAR, chelsea).hot_take
        theirs = book_club.get_wrapped(YEAR, other).hot_take

        assert mine.user == theirs.user == chelsea
        assert mine.is_viewer is True
        assert theirs.is_viewer is False

    def test_own_pick(self, book_club, club):
        """A take on the member's own suggestion is flagged."""
        user, _other, chelsea, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Their pick", club, [2.0, 2.0, 5.0, 2.0, 2.0], suggested_by=chelsea)

        take = find_hot_take(book_club.get_wrapped(YEAR, user))

        assert take is not None
        assert take.is_own_pick is True
        assert take.is_high is True


class TestHotTakeSlide:
    """What the slide says."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        settings.WRAPPED_ENABLED = True

    @staticmethod
    def _slide(client, book_club, viewer) -> str:
        client.force_login(viewer)
        url = reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR})
        content = client.get(url).content.decode()
        start = content.index("pg-wr-hot-take")
        return content[start : content.index("</section>", start)]

    def test_slide_follows_the_divisive_slide(self, book_club, club):
        """The hot take sits right after the most divisive book."""
        user, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Fourth Wing", club, [4.5, 4.5, 1.0, 4.0, 5.0])

        slides = book_club.get_wrapped(YEAR, user).slides

        assert slides[slides.index("divisive") + 1] == "hot_take"

    def test_low_take_copy(self, client, book_club, club):
        """A lone low rating reads as the lone holdout."""
        user, _other, _chelsea, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Fourth Wing", club, [4.5, 4.5, 1.0, 4.0, 5.0])

        slide = self._slide(client, book_club, user)

        assert "Hot take of the year" in slide
        assert "Fourth Wing" in slide
        assert "Chelsea" in slide
        assert "1<span>/5</span>" in slide
        assert "4.5<span>/5</span>" in slide
        assert "The lone holdout" in slide
        assert "The other 4 liked it way more" in slide
        assert "hype goblin" not in slide

    def test_high_take_copy_and_own_pick(self, client, book_club, club):
        """A lone high rating is a lone hype goblin; on their own pick, a hill worth dying on."""
        user, _other, chelsea, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Dune Messiah", club, [2.0, 2.0, 5.0, 2.0, 2.0], suggested_by=chelsea)

        slide = self._slide(client, book_club, user)

        assert "A lone hype goblin" in slide
        assert "saw something the other 4 didn't" in slide
        assert "their own pick, too. A hill worth dying on." in slide
        assert "lone holdout" not in slide

    def test_low_take_on_own_pick(self, client, book_club, club):
        """Rating your own pick far below everyone is a plot twist."""
        user, _other, chelsea, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Oops", club, [4.5, 4.5, 1.0, 4.0, 5.0], suggested_by=chelsea)

        slide = self._slide(client, book_club, user)

        assert "Plot twist: it was their own pick." in slide

    def test_viewer_is_you(self, client, book_club, club):
        """The viewer's own take names them as "You"."""
        _user, _other, chelsea, *_ = club
        _with_split(book_club, club)
        _read(book_club, "Dune Messiah", club, [2.0, 2.0, 5.0, 2.0, 2.0], suggested_by=chelsea)

        slide = self._slide(client, book_club, chelsea)

        assert '<p class="pg-wr-callout-label">You</p>' in slide
        assert "<strong>You</strong> saw something" in slide
        assert "your own pick, too" in slide
        assert "Chelsea" not in slide

    def test_ten_point_slide_shows_the_scale(self, client, book_club, club, book_club_config):
        """Numbers show their 10-point scale."""
        user, *_ = club
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()
        _with_split(book_club, club, scale=TEN)
        _read(book_club, "Far", club, [4, 4, 4, 4, 10], scale=TEN)

        slide = self._slide(client, book_club, user)

        assert "10<span>/10</span>" in slide
        assert "4.0<span>/10</span>" in slide

    def test_long_emoji_name_is_shown(self, client, book_club, club):
        """Long names with emoji come through whole (CSS wraps them)."""
        user, *_ = club
        dragon = _member(book_club, user, "bart", "Bartholomew-Maximilian 🐉")
        members = [*club, dragon]
        _with_split(book_club, members)
        _read(book_club, "Twilight", members, [1.0, 1.0, 1.5, 1.0, 1.0, 5.0])

        slide = self._slide(client, book_club, user)

        assert "Bartholomew-Maximilian 🐉" in slide
