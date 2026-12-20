"""Tests for the Wrapped reader persona slide and share picture (#758)."""

from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import BookClub, BookClubConfiguration, BookClubMembership, BookClubRating
from core.services.wrapped_persona import TRAITS, WrappedPersona, persona_for
from core.tests.test_wrapped import YEAR, _at, _book, _finish, _rate

User = get_user_model()
TEN = BookClubRating.RatingScale.TEN_POINT
# Two members who swing from loving a book to hating it, together, while the viewer gives every book a 3.5.
STEADY_OTHERS = [(4.5, 5), (1, 1.5), (5, 4.5), (1.5, 1)]


def _member(book_club, admin, username: str, first_name: str = "") -> User:
    member = User.objects.create_user(username=username, password="testpass123", first_name=first_name)
    book_club.add_member(user=member, added_by_user=admin)
    return member


def _crew(book_club, admin, count: int) -> list:
    """``count`` extra members."""
    return [_member(book_club, admin, f"reader{i}") for i in range(count)]


def _books(book_club, admin, count: int, **kwargs: object) -> list:
    """``count`` finished books, a month apart, each 30 days long."""
    books = []
    for i in range(count):
        book = _book(f"Book {i}", pages=200)
        _finish(book_club, book, admin, started=_at(1 + i, 1), finished=_at(1 + i, 28), **kwargs)
        books.append(book)
    return books


def _rate_on_day(
    book_club, book, user, value, month: int, day: int, scale=BookClubRating.RatingScale.FIVE_STAR
) -> BookClubRating:
    """A rating made ``day`` days into the month the book started."""
    row = _rate(book_club, book, user, value, scale=scale)
    when = _at(month, 1) + timedelta(days=day)
    BookClubRating.objects.filter(pk=row.pk).update(rated_at=when, created_at=when)
    return row


def _persona(book_club, viewer) -> WrappedPersona | None:
    return book_club.get_wrapped(YEAR, viewer).persona  # type: ignore[return-value]


@pytest.fixture
def club(db, book_club, user, book_club_config):
    """A 5-star club with the test user as admin."""
    return book_club


# ============================================================================
# Who gets which reader type
# ============================================================================


@pytest.mark.smoke
class TestPersonaPicks:
    """Each reader type is reachable, and the viewer's most distinctive trait wins."""

    def test_oracle(self, club, user):
        """Landing next to the club's average on most books, while the others scatter."""
        a, b, c = _crew(club, user, 3)
        books = _books(club, user, 4)
        for book, (x, y, z) in zip(books, [(2, 4, 3), (5, 5, 2), (1, 2, 3), (5, 5, 4)], strict=True):
            _rate(club, book, a, x)
            _rate(club, book, b, y)
            _rate(club, book, c, z)
            _rate(club, book, user, (x + y + z) / 3)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Oracle"
        assert persona.stat == "Your ratings landed within half a star of everyone else's average on 4 of 4 books."
        assert persona.line

    def test_free_spirit(self, club, user):
        """Far from the rest of the club, whichever way."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 4)
        for book, mine in zip(books, (2, 4, 2, 4), strict=True):
            _rate(club, book, a, 6 - mine)
            _rate(club, book, b, 6 - mine)
            _rate(club, book, user, mine)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Free Spirit"
        assert (
            persona.stat == "You stood a star or more from everyone else's average on 4 of 4 books: 2 above, 2 below."
        )

    def test_completionist(self, club, user):
        """Rated every book while the others skipped some."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 6)
        for i, book in enumerate(books):
            _rate(club, book, user, 3 + (i % 3) * 0.5)
            if i < 2:
                _rate(club, book, a, 3.5)
            if i % 3 == 0:
                _rate(club, book, b, 4)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Completionist"
        assert persona.stat == "You rated all 6 of the club's books this year."

    def test_tastemaker(self, club, user):
        """The viewer's picks were the club's best-rated books."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 2, suggested_by=user) + _books(club, user, 2, suggested_by=a)
        for i, book in enumerate(books):
            for member, (mine, theirs) in zip((user, a, b), [(4.5, 2.5), (4.5, 1.5), (5, 3)], strict=True):
                _rate(club, book, member, mine if i < 2 else theirs)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Tastemaker"
        assert persona.stat == "Your 2 picks averaged 4.7/5 with the club. The year's books averaged 3.5/5."

    def test_speed_demon(self, club, user):
        """Rated each book a day or two in, while everyone else took weeks."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 4)
        for i, book in enumerate(books):
            _rate_on_day(club, book, user, 3.5 + (i % 2), 1 + i, 2)
            _rate_on_day(club, book, a, 3.5 + (i % 2), 1 + i, 20)
            _rate_on_day(club, book, b, 3 + (i % 2), 1 + i, 24)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Speed Demon"
        assert (
            persona.stat
            == "You usually rated a book 2 days after the club started it. The rest of the club took about 22 days."
        )

    def test_savorer(self, club, user):
        """Took the whole month every time, while everyone else rated in days."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 4)
        for i, book in enumerate(books):
            _rate_on_day(club, book, user, 3.5 + (i % 2), 1 + i, 27)
            _rate_on_day(club, book, a, 3.5 + (i % 2), 1 + i, 3)
            _rate_on_day(club, book, b, 3 + (i % 2), 1 + i, 5)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Savorer"
        assert (
            persona.stat
            == "You usually took 27 days from a book's start to your rating. The rest of the club took about 4 days."
        )

    def test_wildcard(self, club, user):
        """Ratings all over the scale, in a club that disagrees anyway, so the range is what stands out."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 4)
        for book, (mine, x, y) in zip(books, [(1, 1.5, 4), (5, 4.5, 2), (1, 2, 4.5), (5, 4, 1.5)], strict=True):
            _rate(club, book, user, mine)
            _rate(club, book, a, x)
            _rate(club, book, b, y)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Wildcard"
        assert persona.stat == "Your ratings ran all the way from 1.0 to 5.0/5."

    def test_steady_hand(self, club, user):
        """The same rating every time, while the others swing."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 4)
        for book, (x, y) in zip(books, STEADY_OTHERS, strict=True):
            _rate(club, book, user, 3.5)
            _rate(club, book, a, x)
            _rate(club, book, b, y)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Steady Hand"
        assert persona.stat == "You gave every book a 3.5/5."

    def test_bookworm_when_nothing_stands_out(self, club, user):
        """Middle of the road on everything still earns a kind reader type."""
        a, b = _crew(club, user, 2)
        books = _books(club, user, 5)
        for book, (mine, x, y) in zip(
            books, [(2, 2.5, 3), (3, 2, 2.5), (4, 4.5, 5), (2.5, 1.5, 2), (3.5, 4, 4.5)], strict=True
        ):
            _rate(club, book, user, mine)
            _rate(club, book, a, x)
            _rate(club, book, b, y)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Bookworm"
        assert persona.stat == "You rated 5 books with the club this year."
        assert persona.runners_up == []

    def test_every_trait_is_kind(self):
        """No reader type is an insult."""
        unkind = ("slacker", "lazy", "worst", "loser", "slow", "wrong", "harsh")
        for trait in TRAITS:
            assert not any(word in f"{trait.name} {trait.line}".lower() for word in unkind)


@pytest.mark.smoke
class TestPersonaEdges:
    """Ties, small and big clubs, 10-point scales and who counts."""

    def test_needs_three_rated_books(self, club, user, other_user, other_membership):
        """Two rated books are not enough: no persona and no slide."""
        books = _books(club, user, 3)
        for book in books[:2]:
            _rate(club, book, user, 4)
        for book in books:
            _rate(club, book, other_user, 3)

        wrapped = club.get_wrapped(YEAR, user)

        assert wrapped.persona is None
        assert "persona" not in wrapped.slides
        assert club.get_wrapped(YEAR, other_user).persona is not None

    def test_no_viewer_no_persona(self, club, user):
        """A recap built for nobody in particular has no persona."""
        for book in _books(club, user, 3):
            _rate(club, book, user, 4)

        assert club.get_wrapped(YEAR).persona is None

    def test_ties_go_to_the_first_trait(self, club, user):
        """Alone in the club, every trait scores the same, so the stated order decides."""
        for book in _books(club, user, 3):
            _rate(club, book, user, 4)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Completionist"
        assert persona.runners_up == ["The Steady Hand"]

    def test_same_club_same_answer(self, club, user):
        """The pick is deterministic: the same data gives the same persona every time."""
        a, b = _crew(club, user, 2)
        for book in _books(club, user, 4):
            for member in (user, a, b):
                _rate(club, book, member, 4)

        first = _persona(club, user)

        assert first == _persona(club, user)
        assert first is not None
        assert first.name == "The Oracle"  # everyone agreed: Oracle, Completionist and Steady Hand all tie at 0

    def test_two_member_club_compares_with_the_other_member(self, club, user, other_user, other_membership):
        """With one other member, the viewer is measured against them and against their own ratings."""
        books = _books(club, user, 4)
        for book, mine, theirs in zip(books, (3.5, 3.5, 4, 3.5), (1, 5, 2, 4.5), strict=True):
            _rate(club, book, user, mine)
            _rate(club, book, other_user, theirs)

        mine = _persona(club, user)
        theirs = _persona(club, other_user)

        assert mine is not None
        assert theirs is not None
        assert mine.name == "The Steady Hand"
        assert theirs.name == "The Wildcard"

    def test_ten_point_club(self, club, user, book_club_config):
        """Words and numbers follow a 10-point scale."""
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        club.refresh_from_db()  # drop the cached configuration
        a, b, c = _crew(club, user, 3)
        books = _books(club, user, 4)
        for book, (x, y, z) in zip(books, [(4, 8, 6), (10, 10, 4), (2, 4, 6), (10, 10, 8)], strict=True):
            for member, value in ((a, x), (b, y), (c, z), (user, (x + y + z) / 3)):
                _rate(club, book, member, value, scale=TEN)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Oracle"
        assert "within a point of everyone else's average" in persona.stat

    def test_ten_point_numbers(self, club, user, book_club_config):
        """Ranges show the 10-point scale."""
        book_club_config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        book_club_config.save()
        club.refresh_from_db()  # drop the cached configuration
        a, b = _crew(club, user, 2)
        for book in _books(club, user, 3):
            _rate(club, book, user, 7, scale=TEN)
            _rate(club, book, a, 1, scale=TEN)
            _rate(club, book, b, 10, scale=TEN)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.stat == "You gave every book a 7.0/10."

    def test_members_who_left_still_count_among_the_others(self, club, user, other_user, other_membership):
        """A member who left keeps counting in the comparison; the persona stays about the viewer."""
        books = _books(club, user, 3)
        for book in books:
            _rate(club, book, user, 4)
            _rate(club, book, other_user, 4)
        BookClubMembership.objects.filter(user=other_user, book_club=club).delete()

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Oracle"
        assert persona.stat.endswith("on 3 of 3 books.")

    def test_big_club(self, club, user):
        """Fourteen members: the persona still finds the viewer's standout trait."""
        crew = _crew(club, user, 13)
        books = _books(club, user, 5)
        for b_index, book in enumerate(books):
            _rate_on_day(club, book, user, 3 + (b_index % 2) * 0.5, 1 + b_index, 1)
            for m_index, member in enumerate(crew):
                _rate_on_day(club, book, member, 1 + ((m_index + b_index) % 9) * 0.5, 1 + b_index, 10 + m_index)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name == "The Speed Demon"

    def test_late_and_historical_ratings_say_nothing_about_speed(self, club, user, other_user, other_membership):
        """Ratings added long after a book finished, or as history, don't make anyone a Savorer."""
        books = _books(club, user, 4)
        for i, book in enumerate(books):
            late = _rate_on_day(club, book, user, 3.5 + (i % 2), 1 + i, 200)
            _rate_on_day(club, book, other_user, 3.5 + (i % 2), 1 + i, 3)
            if i == 0:
                BookClubRating.objects.filter(pk=late.pk).update(is_historical=True)

        persona = _persona(club, user)

        assert persona is not None
        assert persona.name != "The Savorer"

    def test_old_ratings_fall_back_to_created_at(self, club, user, other_user, other_membership):
        """Ratings from before rated_at existed use when the row was made."""
        books = _books(club, user, 3)
        for i, book in enumerate(books):
            row = _rate(club, book, user, 4)
            when = _at(1 + i, 2)
            BookClubRating.objects.filter(pk=row.pk).update(rated_at=None, created_at=when)
            _rate_on_day(club, book, other_user, 4, 1 + i, 25)

        persona = _persona(club, user)

        assert persona is not None
        assert "The Speed Demon" in [persona.name, *persona.runners_up]

    def test_persona_is_worked_out_once(self, club, user):
        """The slide, its template and the share picture share one answer."""
        for book in _books(club, user, 3):
            _rate(club, book, user, 4)
        wrapped = club.get_wrapped(YEAR, user)

        assert persona_for(wrapped) is wrapped.persona


# ============================================================================
# The slide and the share picture
# ============================================================================


@pytest.mark.smoke
class TestPersonaSlideAndPicture:
    """The slide sits right before "Your year", and the persona heads the share picture."""

    @pytest.fixture(autouse=True)
    def _wrapped_on(self, settings) -> None:
        settings.WRAPPED_ENABLED = True

    @pytest.fixture
    def steady_year(self, club, user):
        """Four books: the viewer gives each a 3.5 while two others swing between love and hate."""
        a, b = _crew(club, user, 2)
        for book, (x, y) in zip(_books(club, user, 4), STEADY_OTHERS, strict=True):
            _rate(club, book, user, 3.5)
            _rate(club, book, a, x)
            _rate(club, book, b, y)
        return club

    def test_slide_comes_right_before_your_year(self, steady_year, user):
        """The persona leads into the viewer's own slide."""
        slides = steady_year.get_wrapped(YEAR, user).slides

        assert slides.index("persona") == slides.index("you") - 1

    def test_slide_shows_the_persona(self, client, steady_year, user):
        """Kicker, the big type, the playful line, the numbers and the runner-up chips."""
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": steady_year.id, "year": YEAR}))

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        assert "Your reader type" in content
        assert "You&#x27;re the" in content or "You're the" in content
        assert ">Steady Hand<" in content
        assert "Hard to rattle, easy to trust." in content
        assert "You gave every book a 3.5/5." in content
        assert "fa-anchor" in content

    def test_slide_hidden_without_enough_ratings(self, client, club, user, other_user, other_membership):
        """Fewer than three rated books: no persona slide."""
        books = _books(club, user, 3)
        for book in books:
            _rate(club, book, other_user, 4)
        _rate(club, books[0], user, 4)
        client.force_login(user)

        response = client.get(reverse("book_club_wrapped", kwargs={"book_club_id": club.id, "year": YEAR}))

        assert "Your reader type" not in response.content.decode()

    def _drawn(self, wrapped, username: str) -> tuple[list[str], list[str]]:
        from core.services import wrapped_share  # noqa: PLC0415

        texts: list[str] = []
        pills: list[str] = []
        original_text, original_pill = wrapped_share.Card.text, wrapped_share.Card.pill

        def text_spy(card, text, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
            texts.append(text)
            return original_text(card, text, *args, **kwargs)

        def pill_spy(card, text, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
            pills.append(text)
            return original_pill(card, text, *args, **kwargs)

        with patch.object(wrapped_share.Card, "text", text_spy), patch.object(wrapped_share.Card, "pill", pill_spy):
            wrapped_share.render_card(wrapped, "you", username)
        return texts, pills

    def test_share_picture_leads_with_the_persona(self, steady_year, user):
        """The persona takes the critic badge's place on the "you" picture."""
        wrapped = steady_year.get_wrapped(YEAR, user)
        assert wrapped.you is not None
        assert wrapped.you.critic is not None

        texts, pills = self._drawn(wrapped, user.username)

        assert "MY READER TYPE" in texts
        assert set(pills) == {"The Steady Hand"}  # drawn again tighter when the favorite needs room
        assert "My favorite".upper() in texts

    def test_share_picture_keeps_critic_badge_without_a_persona(self, club, user, other_user, other_membership):
        """Two rated books: no persona, so the critic badge stays."""
        books = _books(club, user, 2)
        for book in books:
            _rate(club, book, user, 2)
            _rate(club, book, other_user, 5)
        wrapped = club.get_wrapped(YEAR, user)

        texts, pills = self._drawn(wrapped, user.username)

        assert "MY READER TYPE" not in texts
        assert set(pills) == {"Tough Critic"}

    def test_favorite_still_fits_with_the_persona(self, user):
        """A two-line club name, four tiles, the persona and a long favorite title all fit."""
        from core.services import wrapped_share  # noqa: PLC0415

        club = BookClub.objects.create_with_admin(
            name="The Extraordinarily Long-Named Society of Midnight Readers and Tea Drinkers", admin_user=user
        )
        BookClubConfiguration.objects.get_or_create(book_club=club)
        a, b = _crew(club, user, 2)
        for i in range(4):
            book = _book(f"The Remarkably Long Title of Favorite Book Number {i} Of The Year", pages=300)
            _finish(club, book, user, finished=_at(2 + i))
            _rate(club, book, user, 5 - i / 4)
            _rate(club, book, a, 2)
            _rate(club, book, b, 2.5)
        wrapped = club.get_wrapped(YEAR, user)
        assert wrapped.persona is not None

        attempts: list[tuple[bool, int]] = []
        original = wrapped_share.draw_you_card

        def spy(wrapped, you, username, squeeze):  # noqa: ANN202
            card, fits = original(wrapped, you, username, squeeze)
            attempts.append((fits, card.y))
            return card, fits

        with patch.object(wrapped_share, "draw_you_card", spy):
            wrapped_share.render_card(wrapped, "you", "Maximiliana-Theodora 📚")

        fits, bottom = attempts[-1]
        assert fits
        assert bottom <= wrapped_share.SAFE_BOTTOM + 52
