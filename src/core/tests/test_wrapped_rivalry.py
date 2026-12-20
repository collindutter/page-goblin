"""Tests for Wrapped's "rivalry of the year" slide."""

from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import BookClubConfiguration
from core.services.wrapped_rivalry import RIVALRY_GAP_SHARE, RIVALRY_MIN_SHARED_BOOKS
from core.tests.test_wrapped import TEN, YEAR, _book, _finish, _rate

User = get_user_model()


def _read(book_club, setter, title, ratings, scale=None) -> None:
    """Finish a book and store each (member, rating)."""
    book = _book(title)
    _finish(book_club, book, setter)
    for member, value in ratings:
        if scale is None:
            _rate(book_club, book, member, value)
        else:
            _rate(book_club, book, member, value, scale=scale)


def _member(book_club, admin, username, first_name=""):  # noqa: ANN202
    member = User.objects.create_user(username=username, email=f"{username}@example.com", first_name=first_name)
    book_club.add_member(user=member, added_by_user=admin)
    return member


def _page(client, book_club, viewer) -> str:
    client.force_login(viewer)
    response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": book_club.id, "year": YEAR}))
    assert response.status_code == HTTPStatus.OK
    return response.content.decode()


@pytest.fixture
def trio(user, other_user, other_membership, book_club, book_club_config):
    """Three members of a 5-star club (the third has no first name, so goes by "thirduser")."""
    third = User.objects.create_user(username="thirduser", email="third@example.com", password="testpass123")
    book_club.add_member(user=third, added_by_user=user)
    return user, other_user, third


@pytest.fixture(autouse=True)
def _wrapped_on(settings) -> None:
    settings.WRAPPED_ENABLED = True


@pytest.mark.smoke
class TestRivalryRule:
    """Who the rivals are, and when there are none."""

    def test_picks_the_pair_furthest_apart(self, book_club, trio):
        """The pair with the biggest average gap wins, not the viewer's own pair."""
        user, other_user, third_user = trio
        # user and other_user land 1 star apart; other_user and third_user 2.5 apart; user and third 1.5.
        _read(book_club, user, "Piranesi", [(user, 4.0), (other_user, 5.0), (third_user, 2.5)])
        _read(book_club, user, "Fourth Wing", [(user, 3.0), (other_user, 4.0), (third_user, 1.5)])
        _read(book_club, user, "Dune", [(user, 2.0), (other_user, 3.0), (third_user, 0.5)])

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert rivalry is not None
        assert {rivalry.left, rivalry.right} == {other_user, third_user}
        assert rivalry.average_gap == pytest.approx(2.5)
        assert rivalry.shared_books == RIVALRY_MIN_SHARED_BOOKS
        assert not rivalry.has_viewer

    def test_matches_least_alike_math(self, book_club, user, other_user, other_membership, book_club_config):
        """The gap is the same number as "least alike" on the viewer's own slide."""
        _read(book_club, user, "A", [(user, 5.0), (other_user, 2.0)])
        _read(book_club, user, "B", [(user, 1.0), (other_user, 3.5)])
        _read(book_club, user, "C", [(user, 4.0), (other_user, 4.0)])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.you is not None
        assert wrapped.you.taste_twin is not None
        assert wrapped.rivalry.average_gap == pytest.approx(wrapped.you.taste_twin.average_difference)

    def test_clash_and_common_ground(self, book_club, user, other_user, other_membership, book_club_config):
        """The book they split hardest on, the one they agreed on, and how often they agreed."""
        _read(book_club, user, "Split", [(user, 5.0), (other_user, 1.0)])
        _read(book_club, user, "Close", [(user, 3.0), (other_user, 3.5)])
        _read(book_club, user, "Same", [(user, 4.0), (other_user, 4.0)])
        _read(book_club, user, "Apart", [(user, 1.0), (other_user, 3.0)])

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert rivalry.clash.book.book.title == "Split"
        assert (rivalry.clash.left, rivalry.clash.right) == (5.0, 1.0)
        assert rivalry.common_ground.book.book.title == "Same"
        assert rivalry.common_ground.same
        assert rivalry.agreed_count == 2
        assert rivalry.agreed_phrase == "twice"

    def test_never_agreed(self, book_club, user, other_user, other_membership, book_club_config):
        """No common ground when every book they shared was far apart."""
        for title, mine, theirs in [("A", 5.0, 2.0), ("B", 1.0, 4.0), ("C", 4.5, 2.5)]:
            _read(book_club, user, title, [(user, mine), (other_user, theirs)])

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert rivalry.common_ground is None
        assert rivalry.agreed_count == 0

    def test_hidden_below_the_threshold(self, book_club, user, other_user, other_membership, book_club_config):
        """A pair that lands half a star apart is not a rivalry."""
        for title in ("A", "B", "C", "D"):
            _read(book_club, user, title, [(user, 4.0), (other_user, 3.5)])

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.rivalry is None
        assert "rivalry" not in wrapped.slides

    def test_threshold_is_inclusive(self, book_club, user, other_user, other_membership, book_club_config):
        """Exactly 0.75 stars apart on average (15% of a 5-star scale) is a rivalry."""
        assert pytest.approx(0.75) == 5 * RIVALRY_GAP_SHARE
        _read(book_club, user, "A", [(user, 4.0), (other_user, 3.5)])
        _read(book_club, user, "B", [(user, 4.0), (other_user, 3.0)])
        _read(book_club, user, "C", [(user, 4.0), (other_user, 3.5)])
        _read(book_club, user, "D", [(user, 4.0), (other_user, 3.0)])

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert rivalry is not None
        assert rivalry.average_gap == pytest.approx(0.75)

    def test_needs_three_shared_books(self, book_club, user, other_user, other_membership, book_club_config):
        """Two wildly different ratings are a bad night, not a rivalry."""
        _read(book_club, user, "A", [(user, 5.0), (other_user, 0.5)])
        _read(book_club, user, "B", [(user, 0.5), (other_user, 5.0)])
        _read(book_club, user, "C", [(user, 3.0)])

        assert book_club.get_wrapped(YEAR, user).rivalry is None

    def _regulars_and_a_dropper_in(self, book_club, trio, books: int) -> None:
        """Two regulars rate every book a star apart; third_user rates the first three, 3 stars off."""
        user, other_user, third_user = trio
        for i in range(books):
            ratings = [(user, 4.0), (other_user, 3.0)]
            if i < 3:
                ratings.append((third_user, 1.0))
            _read(book_club, user, f"Book {i}", ratings)

    def test_needs_to_have_read_half_the_books(self, book_club, trio):
        """A member who rated under half the year's books can't be a rival, however far off they were."""
        user, other_user, _ = trio
        self._regulars_and_a_dropper_in(book_club, trio, books=7)  # 3 of 7 is under half

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert {rivalry.left, rivalry.right} == {user, other_user}

    def test_exactly_half_counts(self, book_club, trio):
        """Rating exactly half the year's books is enough."""
        user, _, third_user = trio
        self._regulars_and_a_dropper_in(book_club, trio, books=6)  # 3 of 6

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert {rivalry.left, rivalry.right} == {user, third_user}

    def test_hidden_when_only_drop_ins_disagree(self, book_club, trio):
        """When the only pair far enough apart includes a drop-in, there's no rivalry."""
        user, other_user, third_user = trio
        for i in range(8):
            ratings = [(user, 4.0), (other_user, 4.0)]
            if i < 3:
                ratings.append((third_user, 1.0))
            _read(book_club, user, f"Book {i}", ratings)

        assert book_club.get_wrapped(YEAR, user).rivalry is None

    def test_tie_goes_to_more_shared_books(self, book_club, trio):
        """Equal gaps: the pair with more books in common wins."""
        user, other_user, third_user = trio
        # user vs third_user: 2.0 apart on 4 books; user vs other_user: 2.0 apart on 3 books.
        # By name alone "Other" would come first, so this checks the book count wins.
        _read(book_club, user, "A", [(user, 5.0), (other_user, 3.0), (third_user, 3.0)])
        _read(book_club, user, "B", [(user, 5.0), (other_user, 3.0), (third_user, 3.0)])
        _read(book_club, user, "C", [(user, 5.0), (other_user, 3.0), (third_user, 3.0)])
        _read(book_club, user, "D", [(user, 5.0), (third_user, 3.0)])

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert {rivalry.left, rivalry.right} == {user, third_user}
        assert rivalry.shared_books == 4

    def test_tie_then_names(self, book_club, user, book_club_config):
        """Equal gaps on as many books: the pair whose names come first alphabetically wins."""
        zed = _member(book_club, user, "zed", "Zed")
        amy = _member(book_club, user, "amy", "Amy")
        for title in ("A", "B", "C"):
            _read(book_club, user, title, [(user, 5.0), (zed, 2.0), (amy, 2.0)])

        rivalry = book_club.get_wrapped(YEAR, zed).rivalry

        # Test (the admin) vs Amy beats Test vs Zed; Amy and Zed agree.
        assert {rivalry.left, rivalry.right} == {user, amy}

    def test_members_who_left_never_appear(self, book_club, trio):
        """The furthest-apart pair includes someone who left, so the next pair takes the slide."""
        user, other_user, third_user = trio
        _read(book_club, user, "A", [(user, 4.0), (other_user, 2.5), (third_user, 0.5)])
        _read(book_club, user, "B", [(user, 4.0), (other_user, 2.5), (third_user, 0.5)])
        _read(book_club, user, "C", [(user, 4.0), (other_user, 2.5), (third_user, 0.5)])
        before = book_club.get_wrapped(YEAR, user).rivalry
        assert third_user in {before.left, before.right}

        book_club.memberships.filter(user=third_user).delete()
        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert {rivalry.left, rivalry.right} == {user, other_user}
        assert rivalry.average_gap == pytest.approx(1.5)

    def test_only_rivals_left_hides_slide(self, book_club, user, other_user, other_membership, book_club_config):
        """When one of the only possible rivals left the club, there's no rivalry slide."""
        for title in ("A", "B", "C"):
            _read(book_club, user, title, [(user, 5.0), (other_user, 1.0)])
        book_club.memberships.filter(user=other_user).delete()

        wrapped = book_club.get_wrapped(YEAR, user)

        assert wrapped.rivalry is None
        assert "rivalry" not in wrapped.slides

    def test_slot_is_right_after_critics(self, book_club, user, other_user, other_membership, book_club_config):
        """The slide comes straight after the critics slide."""
        for title, mine, theirs in [("A", 5.0, 2.0), ("B", 1.0, 4.0), ("C", 4.5, 2.5)]:
            _read(book_club, user, title, [(user, mine), (other_user, theirs)])

        slides = book_club.get_wrapped(YEAR, user).slides

        assert slides[slides.index("critics") + 1] == "rivalry"


@pytest.mark.smoke
class TestRivalrySlide:
    """What members see."""

    def test_two_member_club_viewer_is_you(
        self, client, book_club, user, other_user, other_membership, book_club_config
    ):
        """In a two-member club the one pair is the rivalry, and the viewer reads "You"."""
        _read(book_club, user, "Piranesi", [(user, 4.0), (other_user, 4.0)])
        _read(book_club, user, "Fourth Wing", [(user, 1.0), (other_user, 5.0)])
        _read(book_club, user, "Dune", [(user, 2.0), (other_user, 4.5)])

        content = _page(client, book_club, other_user)

        assert "Rivalry of the year" in content
        assert '<span class="pg-wr-rv-name">You</span>' in content
        assert '<span class="pg-wr-rv-name">Test</span>' in content
        assert "2.2 <span>stars apart</span>" in content
        assert "across the 3 books you both rated" in content
        assert "without you two" in content
        assert "Fourth Wing" in content
        assert "Agreed once" in content
        assert "Piranesi" in content
        assert "4.0</strong> each" in content

    def test_viewer_on_the_left(self, book_club, user, other_user, other_membership, book_club_config):
        """The viewer is always P1, whatever their name."""
        for title, mine, theirs in [("A", 5.0, 2.0), ("B", 1.0, 4.0), ("C", 4.5, 2.5)]:
            _read(book_club, user, title, [(user, mine), (other_user, theirs)])

        rivalry = book_club.get_wrapped(YEAR, other_user).rivalry

        assert rivalry.left == other_user
        assert rivalry.left_is_viewer
        assert not rivalry.right_is_viewer
        # Ratings follow the rivals' order: other_user's first.
        assert (rivalry.clash.left, rivalry.clash.right) == (4.0, 1.0)

    def test_onlooker_sees_names_and_they(self, client, book_club, trio):
        """Someone outside the rivalry sees both first names and "they"."""
        user, other_user, third_user = trio
        for title, mine, theirs in [("A", 5.0, 2.0), ("B", 1.0, 4.0), ("C", 4.5, 2.5)]:
            _read(book_club, user, title, [(user, mine), (other_user, theirs)])
        _read(book_club, user, "D", [(third_user, 3.0)])

        content = _page(client, book_club, third_user)

        assert '<span class="pg-wr-rv-name">Other</span>' in content
        assert '<span class="pg-wr-rv-name">Test</span>' in content
        assert "books they both rated" in content
        assert "without these two" in content
        assert "They never agreed. Not once." in content

    def test_ten_point_club_says_points(self, client, book_club, user, other_user, other_membership, book_club_config):
        """A 10-point club reads "points apart", with ratings out of 10, and needs 1.5 points."""
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()
        for title, mine, theirs in [("A", 9, 4), ("B", 3, 8), ("C", 10, 6)]:
            _read(book_club, user, title, [(user, mine), (other_user, theirs)], scale=TEN)

        content = _page(client, book_club, user)

        assert "4.7 <span>points apart</span>" in content
        assert "out of 10" in content
        assert "stars apart" not in content

    def test_ten_point_threshold(self, book_club, user, other_user, other_membership, book_club_config):
        """One point apart on a 10-point club is under 15% of the scale: no rivalry."""
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        book_club.refresh_from_db()
        for title in ("A", "B", "C"):
            _read(book_club, user, title, [(user, 8), (other_user, 7)], scale=TEN)

        assert book_club.get_wrapped(YEAR, user).rivalry is None

    def test_long_names_get_smaller_type(self, client, book_club, user, book_club_config):
        """A long name (or one full of emoji) gets the smaller plate type and stays whole in the page."""
        long = _member(book_club, user, "longname", "Bartholomew-Maximilian 🐉📚")
        for title, mine, theirs in [("A", 5.0, 2.0), ("B", 1.0, 4.0), ("C", 4.5, 2.5)]:
            _read(book_club, user, title, [(user, mine), (long, theirs)])

        content = _page(client, book_club, user)

        assert '<span class="pg-wr-rv-name is-long">Bartholomew-Maximilian 🐉📚</span>' in content

    def test_viewer_who_rated_nothing_still_sees_it(self, client, book_club, trio):
        """The slide is about the club, so a member who rated nothing still sees the rivalry."""
        user, other_user, third_user = trio
        for title, mine, theirs in [("A", 5.0, 2.0), ("B", 1.0, 4.0), ("C", 4.5, 2.5)]:
            _read(book_club, user, title, [(user, mine), (other_user, theirs)])

        content = _page(client, book_club, third_user)

        assert "Rivalry of the year" in content

    def test_big_club(self, book_club, user, book_club_config):
        """With 12 members, the one pair that clashes is found among everyone else's agreement."""
        members = [_member(book_club, user, f"m{i}", f"Member{i:02d}") for i in range(11)]
        for n, title in enumerate(("A", "B", "C", "D")):
            ratings = [(user, 3.5)] + [(m, 3.5) for m in members]
            ratings[4] = (members[3], 5.0 if n % 2 else 1.0)
            ratings[9] = (members[8], 1.0 if n % 2 else 5.0)
            _read(book_club, user, title, ratings)

        rivalry = book_club.get_wrapped(YEAR, user).rivalry

        assert {rivalry.left, rivalry.right} == {members[3], members[8]}
        assert rivalry.average_gap == pytest.approx(4.0)
