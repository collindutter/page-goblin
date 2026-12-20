"""Tests for personal rating scales: 5 stars, 10 points or a member's own words, shown on each club's scale.

Covers how ratings convert between scales, how own words are versioned so old ratings keep their
meaning, which scale a member rates on in each club, the settings page, rating and re-rating through
the book page and the current book card, and how clubs show and average ratings made on mixed scales.
"""

import importlib
import itertools
import json
import re
import time
from datetime import timedelta
from http import HTTPStatus

import pytest
from django.apps import apps as django_apps
from django.contrib.messages import get_messages
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, migrations, transaction
from django.db.models import RestrictedError
from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone

from core.forms import RatingScalePreferenceForm, get_rating_form_class
from core.management.commands.seed_data import give_member_own_words
from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubRating,
    CustomRatingScaleVersion,
    Meeting,
    RatingScaleSpec,
    User,
    format_rating_number,
)

FIVE = BookClubRating.RatingScale.FIVE_STAR
TEN = BookClubRating.RatingScale.TEN_POINT
CUSTOM = BookClubRating.RatingScale.CUSTOM
WORDS_4 = ["bad", "okay", "good", "great"]
WORDS_5 = ["bad", "okay", "good", "great", "amazing"]


def editor_rows(html: str) -> list[str]:
    """Return the text in each row of the settings page's word editor, top to bottom (not the add-row template)."""
    return re.findall(r'<input type="text"\s+name="words"\s+value="([^"]*)"', html.split("<template", 1)[0])


def best_first(words: list[str]) -> list[str]:
    """Return words in the order a member types them on the settings page: best first."""
    return list(reversed(words))


# ============================================================================
# Helpers
# ============================================================================


def make_user(username: str) -> User:
    """Create a member with a throwaway password."""
    return User.objects.create_user(username=username, email=f"{username}@example.com", password="testpass123")


def make_club(name: str, admin: User, scale: str = FIVE) -> BookClub:
    """Create a club with the given admin and club scale."""
    club = BookClub.objects.create_with_admin(name=name, admin_user=admin)
    config, _ = BookClubConfiguration.objects.get_or_create(book_club=club)
    config.rating_scale_type = scale
    config.save()
    return BookClub.objects.get(id=club.id)


def set_club_scale(club: BookClub, scale: str) -> BookClub:
    """Change a club's scale and return the club fresh from the database."""
    BookClubConfiguration.objects.filter(book_club=club).update(rating_scale_type=scale)
    return BookClub.objects.get(id=club.id)


def use_words(user: User, words: list[str]) -> CustomRatingScaleVersion:
    """Give the user their own words and switch them to rating in words."""
    version, _ = CustomRatingScaleVersion.objects.save_words(user, words)
    user.rating_scale_preference = User.RatingScalePreference.CUSTOM
    user.save(update_fields=["rating_scale_preference"])
    return version


def use_preference(user: User, preference: str) -> None:
    """Use preference."""
    user.rating_scale_preference = preference
    user.save(update_fields=["rating_scale_preference"])


def word_rating(
    club: BookClub, book: Book, user: User, word: str, version: CustomRatingScaleVersion, **kwargs: object
) -> BookClubRating:
    """Rate a book with one of a member's words, on the given version of their words."""
    return BookClubRating.objects.create(
        book_club=club,
        book=book,
        rated_by_user=user,
        rating=version.words.index(word) + 1,
        rating_scale=CUSTOM,
        custom_scale_version=version,
        **kwargs,
    )


def number_rating(
    club: BookClub, book: Book, user: User, value: float, scale: str = FIVE, **kwargs: object
) -> BookClubRating:
    """Rate a book with a number on a 5-star or 10-point scale."""
    return BookClubRating.objects.create(
        book_club=club, book=book, rated_by_user=user, rating=value, rating_scale=scale, **kwargs
    )


def read_book(club: BookClub, book: Book, by: User) -> None:
    """Make the club read a book: set it current, then clear it so its reading period is closed."""
    club.set_current_book(book=book, set_by_user=by)
    club.clear_current_book(cleared_by_user=by)


def detail_url(club: BookClub, book: Book) -> str:
    """Return the book page URL."""
    return reverse("book_detail", kwargs={"book_club_id": club.id, "book_id": book.id})


def rate_url(club: BookClub, book: Book) -> str:
    """Return the URL that rates a book from its page."""
    return reverse("rate_book", kwargs={"book_club_id": club.id, "book_id": book.id})


def card_url(club: BookClub) -> str:
    """Return the URL the current book card saves ratings to (the one rating endpoint, for the overview)."""
    assert club.current_book is not None
    return rate_url(club, club.current_book) + "?view=overview"


def messages_of(response) -> list[str]:
    """Return every message stored on the request."""
    return [str(m) for m in get_messages(response.wsgi_request)]


def page_scale(user: User, club: BookClub, *, card: bool = False) -> str:
    """Return the scale name a freshly loaded rating page would send back for this member and club."""
    user = User.objects.get(pk=user.pk)
    club = BookClub.objects.get(pk=club.pk)
    existing = None
    if card and club.current_book is not None:
        existing = BookClubRating.objects.filter(book_club=club, book=club.current_book, rated_by_user=user).first()
    return user.get_rating_scale_for(club, existing).token


def patch_card(client, club: BookClub, value, scale: str | None = None) -> object:
    """Save a rating from the current book card, as Datastar does, with the scale the card was drawn on."""
    body = {"rating": value}
    if scale is not None:
        body["scale"] = scale
    return client.patch(card_url(club), data=json.dumps(body), content_type="application/json")


def ledger(html: str) -> list[tuple[str, str, str]]:
    """Return (username, club-scale value, own words or "") for each row of the book page's rating list."""
    block = re.search(r'<ul class="pg-rating-ledger.*?</ul>', html, re.DOTALL)
    assert block, "rating list not found"
    rows = []
    for row in re.findall(r'<li class="pg-list-row">(.*?)</li>', block.group(0), re.DOTALL):
        name = re.search(r'href="/u/([^/"]+)/', row)
        value = re.search(r'<span class="font-semibold text-primary">\s*([^<]+?)\s*(?:<|$)', row)
        own = re.search(r'<span class="text-xs text-muted"[^>]*>([^<]+)</span>', row)
        rows.append((name.group(1) if name else "?", value.group(1) if value else "", own.group(1) if own else ""))
    return rows


@pytest.fixture
def alice(db):
    """Club admin."""
    return make_user("alice")


@pytest.fixture
def bob(db):
    """A member."""
    return make_user("bob")


@pytest.fixture
def carol(db):
    """Another member."""
    return make_user("carol")


@pytest.fixture
def five_club(alice, bob, carol):
    """A 5-star club with alice (admin), bob and carol."""
    club = make_club("Five Star Club", alice, FIVE)
    club.add_member(user=bob, added_by_user=alice)
    club.add_member(user=carol, added_by_user=alice)
    return club


@pytest.fixture
def ten_club(alice, bob, carol):
    """A 10-point club with the same three members."""
    club = make_club("Ten Point Club", alice, TEN)
    club.add_member(user=bob, added_by_user=alice)
    club.add_member(user=carol, added_by_user=alice)
    return club


@pytest.fixture
def novel(db):
    """A book."""
    return Book.objects.create(title="The Novel", author="A. Writer")


@pytest.fixture
def memoir(db):
    """A second book."""
    return Book.objects.create(title="The Memoir", author="B. Writer")


@pytest.fixture
def poems(db):
    """A third book."""
    return Book.objects.create(title="The Poems", author="C. Writer")


# ============================================================================
# Converting and showing values
# ============================================================================


class TestFormatRatingNumber:
    """Display rounds to one decimal, halves up, and drops a trailing .0."""

    @pytest.mark.parametrize(
        ("value", "shown"),
        [
            (3.75, "3.8"),
            (1.25, "1.3"),  # plain round() would give 1.2
            (6.25, "6.3"),
            (4.0, "4"),
            (10, "10"),
            (0, "0"),
            (5 / 3, "1.7"),
            (10 / 3, "3.3"),
            (7.333333, "7.3"),
            (4.95, "5"),
        ],
    )
    def test_formats(self, value, shown):
        """Formats."""
        assert format_rating_number(value) == shown


class TestRatingScaleSpec:
    """The scale a rating is made on: its top value, how a value reads, and matching ratings."""

    def test_built_in_scales(self):
        """Built in scales."""
        assert RatingScaleSpec(FIVE).max_value == 5
        assert RatingScaleSpec(TEN).max_value == 10
        assert RatingScaleSpec(FIVE).format_value(4.5) == "4.5/5"
        assert RatingScaleSpec(FIVE).format_value(4.0) == "4/5"
        assert RatingScaleSpec(TEN).format_value(7.3) == "7.3/10"
        assert not RatingScaleSpec(FIVE).is_custom
        assert RatingScaleSpec(FIVE).words == []

    def test_own_words(self, alice):
        """Own words."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        spec = RatingScaleSpec(CUSTOM, version)
        assert spec.is_custom
        assert spec.max_value == 4
        assert spec.words == WORDS_4
        assert [spec.format_value(n) for n in (1, 2, 3, 4)] == WORDS_4
        assert spec.format_value(3.0) == "good"

    def test_own_words_without_a_version_is_an_error(self):
        """Own words without a version is an error."""
        with pytest.raises(ValueError, match="needs a version"):
            _ = RatingScaleSpec(CUSTOM).max_value

    def test_matches_needs_same_scale_and_same_version(self, five_club, novel, alice):
        """Matches needs same scale and same version."""
        v1 = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        v2 = CustomRatingScaleVersion.objects.save_words(alice, WORDS_5)[0]
        rating = word_rating(five_club, novel, alice, "good", v1)
        assert RatingScaleSpec(CUSTOM, v1).matches(rating)
        assert not RatingScaleSpec(CUSTOM, v2).matches(rating)
        assert not RatingScaleSpec(FIVE).matches(rating)
        star = number_rating(five_club, novel, make_user("dave"), 4)
        assert RatingScaleSpec(FIVE).matches(star)
        assert not RatingScaleSpec(TEN).matches(star)

    def test_for_club(self, five_club, ten_club):
        """A club's own scale comes from its settings."""
        assert RatingScaleSpec.for_club(five_club) == RatingScaleSpec(FIVE)
        assert RatingScaleSpec.for_club(ten_club) == RatingScaleSpec(TEN)


class TestWordConversion:
    """Word k of n is k/n of any club scale, exactly."""

    @pytest.mark.parametrize("count", range(2, 11))
    def test_every_word_of_every_length(self, five_club, novel, alice, count):
        """Every word of every length."""
        words = [f"w{n}" for n in range(1, count + 1)]
        version = CustomRatingScaleVersion.objects.save_words(alice, words)[0]
        for step in range(1, count + 1):
            rating = BookClubRating(
                book_club=five_club,
                book=novel,
                rated_by_user=alice,
                rating=step,
                rating_scale=CUSTOM,
                custom_scale_version=version,
            )
            assert rating.normalize_rating(FIVE) == pytest.approx(step / count * 5)
            assert rating.normalize_rating(TEN) == pytest.approx(step / count * 10)
            assert rating.rating_display == f"w{step}"
        # The top word is the top of any scale; the bottom word is above zero
        top = BookClubRating(rating=count, rating_scale=CUSTOM, custom_scale_version=version)
        assert top.normalize_rating(FIVE) == 5
        bottom = BookClubRating(rating=1, rating_scale=CUSTOM, custom_scale_version=version)
        assert 0 < (bottom.normalize_rating(TEN) or 0) < 10

    def test_four_words_on_each_club_scale(self, alice):
        """Four words on each club scale."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        assert version.conversions(5) == [("bad", "1.3"), ("okay", "2.5"), ("good", "3.8"), ("great", "5")]
        assert version.conversions(10) == [("bad", "2.5"), ("okay", "5"), ("good", "7.5"), ("great", "10")]


class TestDisplayOnScale:
    """A club shows each rating on its own scale; a rating made on that scale shows as entered."""

    def test_same_scale_shows_as_entered(self):
        """Same scale shows as entered."""
        assert BookClubRating(rating=4.5, rating_scale=FIVE).display_on_scale(FIVE) == "4.5/5"
        assert BookClubRating(rating=7.3, rating_scale=TEN).display_on_scale(TEN) == "7.3/10"
        assert BookClubRating(rating=0.0, rating_scale=TEN).display_on_scale(TEN) == "0/10"

    def test_number_scales_convert_both_ways(self):
        """Number scales convert both ways."""
        assert BookClubRating(rating=4.5, rating_scale=FIVE).display_on_scale(TEN) == "9/10"
        assert BookClubRating(rating=0.5, rating_scale=FIVE).display_on_scale(TEN) == "1/10"
        assert BookClubRating(rating=7.3, rating_scale=TEN).display_on_scale(FIVE) == "3.7/5"
        assert BookClubRating(rating=10, rating_scale=TEN).display_on_scale(FIVE) == "5/5"

    def test_words_convert(self, alice):
        """Words convert."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        good = BookClubRating(rating=3, rating_scale=CUSTOM, custom_scale_version=version)
        assert good.display_on_scale(FIVE) == "3.8/5"
        assert good.display_on_scale(TEN) == "7.5/10"
        assert good.rating_display == "good"
        assert not good.is_on_scale(FIVE)

    def test_didnt_read(self):
        """A rating with no value reads as didn't read on any scale."""
        assert BookClubRating(rating=None, rating_scale=FIVE).display_on_scale(TEN) == "Didn't read"
        assert BookClubRating(rating=None, rating_scale=FIVE).rating_display == "Didn't read"

    def test_value_is_stored_exactly_and_only_display_rounds(self, five_club, novel, alice, bob):
        """Value is stored exactly and only display rounds."""
        version = use_words(alice, ["bad", "okay", "good"])
        rating, _, _ = BookClubRating.objects.create_or_update_rating(
            book=novel,
            book_club=five_club,
            user=alice,
            rating_value=2,
            rating_scale=CUSTOM,
            custom_scale_version=version,
        )
        rating.refresh_from_db()
        assert rating.rating == 2
        assert rating.custom_scale_version == version
        assert rating.normalize_rating(FIVE) == pytest.approx(10 / 3)
        assert rating.display_on_scale(FIVE) == "3.3/5"
        ten, _, _ = BookClubRating.objects.create_or_update_rating(
            book=novel, book_club=five_club, user=bob, rating_value=7.3, rating_scale=TEN
        )
        ten.refresh_from_db()
        assert ten.rating == 7.3
        assert ten.normalize_rating(FIVE) == pytest.approx(3.65)


# ============================================================================
# Versions of a member's own words
# ============================================================================


class TestWordVersions:
    """Changed words make a new version; old ratings keep the version they were made on."""

    def test_first_save_is_version_one(self, alice):
        """First save is version one."""
        version, created = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)
        assert created
        assert version.version == 1
        assert CustomRatingScaleVersion.objects.current_for(alice) == version

    def test_same_words_add_no_version(self, alice):
        """Same words add no version."""
        first, _ = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)
        again, created = CustomRatingScaleVersion.objects.save_words(alice, list(WORDS_4))
        assert not created
        assert again == first
        assert CustomRatingScaleVersion.objects.filter(user=alice).count() == 1

    @pytest.mark.parametrize(
        "changed",
        [
            WORDS_5,  # a step added at the top
            ["bad", "good", "great"],  # a step removed
            ["meh", "okay", "good", "great"],  # a word renamed
            ["great", "good", "okay", "bad"],  # reordered
            ["bad", "okay", "good", "Great"],  # case counts as a change
        ],
    )
    def test_any_change_adds_a_version(self, alice, changed):
        """Any change adds a version."""
        CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)
        version, created = CustomRatingScaleVersion.objects.save_words(alice, changed)
        assert created
        assert version.version == 2
        assert version.words == changed
        assert CustomRatingScaleVersion.objects.current_for(alice) == version

    def test_going_back_to_old_words_is_a_new_version(self, alice):
        """Going back to old words is a new version."""
        v1, _ = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)
        CustomRatingScaleVersion.objects.save_words(alice, WORDS_5)
        v3, created = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)
        assert created
        assert v3.version == 3
        assert v3 != v1

    def test_versions_count_per_member(self, alice, bob):
        """Versions count per member."""
        CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)
        CustomRatingScaleVersion.objects.save_words(alice, WORDS_5)
        bobs, _ = CustomRatingScaleVersion.objects.save_words(bob, ["no", "yes"])
        assert bobs.version == 1
        assert CustomRatingScaleVersion.objects.current_for(bob).words == ["no", "yes"]
        assert CustomRatingScaleVersion.objects.current_for(make_user("zed")) is None

    def test_version_numbers_are_unique_per_member(self, alice):
        """Version numbers are unique per member."""
        CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)
        with pytest.raises(IntegrityError), transaction.atomic():
            CustomRatingScaleVersion.objects.create(user=alice, version=1, words=["a", "b"])

    def test_adding_a_step_keeps_old_meaning(self, five_club, novel, memoir, alice):
        """Good of 4 words is 3.75/5; after adding "amazing", good of 5 words is 3/5, but the old rating stays 3.75."""
        v1 = use_words(alice, WORDS_4)
        old = word_rating(five_club, novel, alice, "good", v1)
        v2 = use_words(alice, WORDS_5)
        new = word_rating(five_club, memoir, alice, "good", v2)

        old.refresh_from_db()
        new.refresh_from_db()
        assert old.rating_display == new.rating_display == "good"
        assert old.normalize_rating(FIVE) == pytest.approx(3.75)
        assert new.normalize_rating(FIVE) == pytest.approx(3.0)
        assert old.display_on_scale(FIVE) == "3.8/5"
        assert new.display_on_scale(FIVE) == "3/5"

    def test_removing_a_step_keeps_old_ratings_on_it(self, five_club, novel, alice):
        """Removing a step keeps old ratings on it."""
        v1 = use_words(alice, WORDS_5)
        old = word_rating(five_club, novel, alice, "amazing", v1)
        use_words(alice, WORDS_4)
        old.refresh_from_db()
        assert old.rating_display == "amazing"
        assert old.normalize_rating(TEN) == 10

    def test_renaming_keeps_the_old_word_on_old_ratings(self, five_club, novel, alice):
        """Renaming keeps the old word on old ratings."""
        v1 = use_words(alice, WORDS_4)
        old = word_rating(five_club, novel, alice, "bad", v1)
        use_words(alice, ["awful", "okay", "good", "great"])
        old.refresh_from_db()
        assert old.rating_display == "bad"

    def test_a_version_in_use_cannot_be_deleted(self, five_club, novel, alice):
        """A version in use cannot be deleted."""
        v1 = use_words(alice, WORDS_4)
        word_rating(five_club, novel, alice, "okay", v1)
        with pytest.raises(RestrictedError):
            v1.delete()

    def test_deleting_the_member_removes_their_words_and_ratings(self, five_club, novel, bob):
        """Deleting the member removes their words and ratings."""
        version = use_words(bob, WORDS_4)
        word_rating(five_club, novel, bob, "great", version)
        bob.delete()
        assert not CustomRatingScaleVersion.objects.filter(id=version.id).exists()
        assert not BookClubRating.objects.filter(book=novel).exists()


class TestRatingIntegrity:
    """A word rating always names its words; a number rating never does."""

    def test_word_rating_needs_its_words(self, five_club, novel, alice):
        """Word rating needs its words."""
        with pytest.raises(IntegrityError), transaction.atomic():
            BookClubRating.objects.create(
                book_club=five_club, book=novel, rated_by_user=alice, rating=2, rating_scale=CUSTOM
            )

    def test_number_rating_cannot_point_at_words(self, five_club, novel, alice):
        """Number rating cannot point at words."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        with pytest.raises(IntegrityError), transaction.atomic():
            BookClubRating.objects.create(
                book_club=five_club,
                book=novel,
                rated_by_user=alice,
                rating=2,
                rating_scale=FIVE,
                custom_scale_version=version,
            )

    def test_existing_ratings_without_words_still_work(self, five_club, novel, alice):
        """Ratings from before this change have no words version and read exactly as before."""
        rating = BookClubRating.objects.create(book_club=five_club, book=novel, rated_by_user=alice, rating=4)
        rating.refresh_from_db()
        assert rating.rating_scale == FIVE
        assert rating.custom_scale_version is None
        assert rating.rating_display == "4/5"
        assert rating.max_rating == 5
        assert str(rating) == "alice's rating: 4/5"

    @pytest.mark.parametrize("value", [0, 5, 2.5, -1])
    def test_clean_rejects_values_off_the_words(self, alice, value):
        """Clean rejects values off the words."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        rating = BookClubRating(rating=value, rating_scale=CUSTOM, custom_scale_version=version)
        with pytest.raises(ValidationError):
            rating.clean()

    def test_clean_accepts_each_word(self, alice):
        """Clean accepts each word."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        for step in range(1, 5):
            BookClubRating(rating=step, rating_scale=CUSTOM, custom_scale_version=version, rated_by_user=alice).clean()

    @pytest.mark.parametrize("value", [0, 6, 3.5])
    def test_manager_rejects_values_off_the_words(self, five_club, novel, alice, value):
        """Manager rejects values off the words."""
        version = CustomRatingScaleVersion.objects.save_words(alice, ["bad", "okay", "good", "great", "wow"])[0]
        with pytest.raises(ValidationError):
            BookClubRating.objects.create_or_update_rating(
                book=novel,
                book_club=five_club,
                user=alice,
                rating_value=value,
                rating_scale=CUSTOM,
                custom_scale_version=version,
            )
        assert not BookClubRating.objects.filter(book=novel).exists()

    def test_manager_rejects_words_without_a_version(self, five_club, novel, alice):
        """Manager rejects words without a version."""
        with pytest.raises(ValueError, match="needs a version"):
            BookClubRating.objects.create_or_update_rating(
                book=novel, book_club=five_club, user=alice, rating_value=2, rating_scale=CUSTOM
            )


# ============================================================================
# Which scale a member rates on
# ============================================================================


class TestScaleForMember:
    """get_rating_scale_for picks the member's personal scale, else their rating's, else the club's."""

    def test_default_follows_each_club(self, alice, five_club, ten_club):
        """Default follows each club."""
        assert alice.rating_scale_preference == User.RatingScalePreference.CLUB
        assert alice.get_rating_scale_for(five_club) == RatingScaleSpec(FIVE)
        assert alice.get_rating_scale_for(ten_club) == RatingScaleSpec(TEN)

    @pytest.mark.parametrize(("preference", "kind"), [("five_star", FIVE), ("ten_point", TEN)])
    def test_number_preference_wins_in_every_club(self, alice, five_club, ten_club, preference, kind):
        """Number preference wins in every club."""
        use_preference(alice, preference)
        assert alice.get_rating_scale_for(five_club) == RatingScaleSpec(kind)
        assert alice.get_rating_scale_for(ten_club) == RatingScaleSpec(kind)

    def test_words_use_the_newest_version(self, alice, five_club, ten_club):
        """Words use the newest version."""
        use_words(alice, WORDS_4)
        v2 = use_words(alice, WORDS_5)
        assert alice.get_rating_scale_for(five_club) == RatingScaleSpec(CUSTOM, v2)
        assert alice.get_rating_scale_for(ten_club) == RatingScaleSpec(CUSTOM, v2)

    def test_words_picked_but_none_saved_falls_back_to_club(self, alice, ten_club):
        """Words picked but none saved falls back to club."""
        use_preference(alice, User.RatingScalePreference.CUSTOM)
        assert alice.get_rating_scale_for(ten_club) == RatingScaleSpec(TEN)

    def test_following_club_keeps_an_existing_number_ratings_scale(self, alice, five_club, novel):
        """Following club keeps an existing number ratings scale."""
        rating = number_rating(five_club, novel, alice, 7, TEN)
        assert alice.get_rating_scale_for(five_club, rating) == RatingScaleSpec(TEN)
        assert alice.get_rating_scale_for(five_club) == RatingScaleSpec(FIVE)

    def test_following_club_ignores_an_existing_word_rating(self, alice, ten_club, novel):
        """Following club ignores an existing word rating."""
        version = use_words(alice, WORDS_4)
        rating = word_rating(ten_club, novel, alice, "good", version)
        use_preference(alice, User.RatingScalePreference.CLUB)
        assert alice.get_rating_scale_for(ten_club, rating) == RatingScaleSpec(TEN)

    def test_personal_choice_ignores_existing_rating(self, alice, five_club, novel):
        """Personal choice ignores existing rating."""
        rating = number_rating(five_club, novel, alice, 4)
        use_preference(alice, User.RatingScalePreference.TEN_POINT)
        assert alice.get_rating_scale_for(five_club, rating) == RatingScaleSpec(TEN)

    def test_didnt_read_record_does_not_set_the_scale(self, alice, five_club, novel):
        """Didnt read record does not set the scale."""
        rating = BookClubRating.objects.create(
            book_club=five_club, book=novel, rated_by_user=alice, rating=None, rating_scale=TEN
        )
        assert alice.get_rating_scale_for(five_club, rating) == RatingScaleSpec(FIVE)


class TestRatingForms:
    """The rating form matches the scale."""

    def test_word_form_takes_word_numbers(self, alice):
        """Word form takes word numbers."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        form_class = get_rating_form_class(RatingScaleSpec(CUSTOM, version))
        form = form_class({"rating": "3"})
        assert form.is_valid()
        assert form.cleaned_data["rating"] == 3

    @pytest.mark.parametrize("value", ["0", "5", "2.5", "good", ""])
    def test_word_form_rejects_other_values(self, alice, value):
        """Word form rejects other values."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        form = get_rating_form_class(RatingScaleSpec(CUSTOM, version))({"rating": value})
        assert not form.is_valid()

    def test_word_form_requires_a_pick(self, alice):
        """An empty pick is refused (the card clears a rating with DELETE instead)."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        form = get_rating_form_class(RatingScaleSpec(CUSTOM, version))({"rating": ""})
        assert not form.is_valid()
        assert form.errors["rating"] == ["Rating is required."]

    def test_word_form_renders_each_word_with_the_pick_checked(self, alice):
        """Word form renders each word with the pick checked."""
        version = CustomRatingScaleVersion.objects.save_words(alice, WORDS_4)[0]
        form = get_rating_form_class(RatingScaleSpec(CUSTOM, version))(initial={"rating": 2})
        html = str(form["rating"])
        assert re.findall(r"<span>([^<]+)</span>", html) == ["great", "good", "okay", "bad"]
        assert re.findall(r'value="(\d+)"', html) == ["4", "3", "2", "1"]  # best first, stored numbers unchanged
        assert re.findall(r'value="(\d+)"\s+checked', html) == ["2"]

    def test_number_scales_keep_their_forms(self):
        """Number scales keep their forms."""
        assert get_rating_form_class(RatingScaleSpec(FIVE)).__name__ == "RateBookForm"
        assert get_rating_form_class(RatingScaleSpec(TEN)).__name__ == "TenPointRateBookForm"
        assert get_rating_form_class(TEN).__name__ == "TenPointRateBookForm"


# ============================================================================
# Settings page
# ============================================================================


class TestRatingScaleSettings:
    """The Rating Scale page under account settings."""

    url = "/accounts/rating-scale/"

    def test_needs_sign_in(self, client, db):
        """Needs sign in."""
        response = client.get(self.url)
        assert response.status_code == HTTPStatus.FOUND
        assert "login" in response.url

    def test_default_page(self, client, alice):
        """Default page."""
        client.force_login(alice)
        response = client.get(self.url)
        html = response.content.decode()
        assert response.status_code == HTTPStatus.OK
        assert response.context["form"].initial["preference"] == "club"
        assert "Use each club&#x27;s scale" in html
        assert "My own words" in html
        assert "How clubs see your words" not in html
        assert 'href="/accounts/rating-scale/"' in html  # its tab in account settings

    @pytest.mark.parametrize("preference", ["club", "five_star", "ten_point"])
    def test_save_number_choice(self, client, alice, preference):
        """Save number choice."""
        client.force_login(alice)
        response = client.post(self.url, {"preference": preference, "words": ["ignored", "words"]})
        assert response.status_code == HTTPStatus.FOUND
        alice.refresh_from_db()
        assert alice.rating_scale_preference == preference
        assert not CustomRatingScaleVersion.objects.filter(user=alice).exists()

    def test_words_are_entered_best_first_and_stored_worst_first(self, client, alice):
        """The top row is the best word; storage keeps the worst word first."""
        client.force_login(alice)
        response = client.post(self.url, {"preference": "custom", "words": ["great", "good", "okay", "bad"]})
        assert response.status_code == HTTPStatus.FOUND
        assert messages_of(response) == ["Saved your words."]
        alice.refresh_from_db()
        assert alice.rating_scale_preference == "custom"
        version = CustomRatingScaleVersion.objects.current_for(alice)
        assert version.words == WORDS_4
        assert version.words_best_first == ["great", "good", "okay", "bad"]

    def test_demo_words_best_first_put_the_top_word_at_the_top_of_every_club(
        self, client, alice, five_club, ten_club, novel
    ):
        """Typing "gotta have it, love it, like it" makes "gotta have it" a 5/5 and a 10/10."""
        client.force_login(alice)
        client.post(self.url, {"preference": "custom", "words": ["gotta have it", "love it", "like it"]})
        version = CustomRatingScaleVersion.objects.current_for(alice)
        assert version.words == ["like it", "love it", "gotta have it"]
        top = word_rating(five_club, novel, alice, "gotta have it", version)
        bottom = word_rating(ten_club, novel, alice, "like it", version)
        assert top.rating == len(version.words)
        assert top.normalize_rating(FIVE) == 5
        assert top.display_on_scale(TEN) == "10/10"
        assert bottom.rating == 1
        assert bottom.display_on_scale(FIVE) == "1.7/5"

    def test_reordering_rows_makes_a_new_version_with_the_new_meaning(self, client, alice, five_club, novel):
        """Moving a word up the list is a real change: a new version, and old ratings keep their meaning."""
        v1 = use_words(alice, WORDS_4)
        old = word_rating(five_club, novel, alice, "great", v1)
        client.force_login(alice)
        client.post(self.url, {"preference": "custom", "words": ["good", "great", "okay", "bad"]})
        v2 = CustomRatingScaleVersion.objects.current_for(alice)
        assert v2.version == 2
        assert v2.words == ["bad", "okay", "great", "good"]
        old.refresh_from_db()
        assert old.custom_scale_version == v1
        assert old.rating_display == "great"
        assert old.normalize_rating(FIVE) == 5

    def test_save_words_trims_and_drops_empty_rows(self, client, alice):
        """Save words trims each row and drops rows left empty."""
        client.force_login(alice)
        response = client.post(
            self.url, {"preference": "custom", "words": ["  great ", "", "good", "   ", " okay", "bad  ", ""]}
        )
        assert response.status_code == HTTPStatus.FOUND
        assert CustomRatingScaleVersion.objects.current_for(alice).words == WORDS_4

    def test_page_shows_current_words_and_conversions_best_first(self, client, alice):
        """The editor and the table both list the best word first."""
        use_words(alice, WORDS_4)
        client.force_login(alice)
        response = client.get(self.url)
        html = response.content.decode()
        # Words saved without values start the editor at evenly spaced half stars
        assert response.context["form"].initial["words"] == [("great", 5.0), ("good", 4.0), ("okay", 2.5), ("bad", 1.5)]
        assert response.context["conversions"] == [
            ("great", "5", "10"),
            ("good", "3.8", "7.5"),
            ("okay", "2.5", "5"),
            ("bad", "1.3", "2.5"),
        ]
        rows = editor_rows(html)
        assert rows[:4] == ["great", "good", "okay", "bad"]
        assert "How clubs see your saved words" in html
        assert "3.8/5" in html
        assert "7.5/10" in html
        assert html.index(">great<") < html.index(">bad<")

    def test_editor_has_one_spare_row_without_javascript(self, client, alice):
        """The editor adds one empty row, so a member without JavaScript can still add a word."""
        use_words(alice, WORDS_4)
        client.force_login(alice)
        html = client.get(self.url).content.decode()
        rows = editor_rows(html)
        assert rows == ["great", "good", "okay", "bad", ""]
        assert html.split("<template", 1)[0].count("data-spare") == 1

    def test_editor_has_no_spare_row_at_the_limit(self, client, alice):
        """At ten words there's no spare row."""
        use_words(alice, [f"w{n}" for n in range(10)])
        client.force_login(alice)
        html = client.get(self.url).content.decode()
        assert len(editor_rows(html)) == 10
        assert "data-spare" not in html.split("<template", 1)[0]

    def test_editor_starts_with_example_placeholders(self, client, alice):
        """With no words yet, the editor shows three empty rows with the demo words as hints."""
        client.force_login(alice)
        html = client.get(self.url).content.decode()
        assert re.findall(r'placeholder="([^"]*)"', html)[:3] == ["gotta have it", "love it", "like it"]
        assert "gotta have it, love it, like it" in html

    def test_editor_enforces_limits_in_the_browser(self, client, alice):
        """The editor carries the word limits for its buttons and a max length on every row."""
        client.force_login(alice)
        html = client.get(self.url).content.decode()
        assert 'data-min="2"' in html
        assert 'data-max="10"' in html
        assert 'maxlength="30"' in html
        assert "Each word can only be used once." in html  # the browser check's message

    def test_refused_words_come_back_in_the_order_typed(self, client, alice):
        """When a save is refused, the rows come back as the member typed them, so nothing is lost."""
        client.force_login(alice)
        response = client.post(self.url, {"preference": "custom", "words": ["great", "Good", "good"]})
        html = response.content.decode()
        rows = editor_rows(html)
        assert rows[:3] == ["great", "Good", "good"]
        assert "only be used once" in html

    def test_saving_same_words_adds_no_version(self, client, alice):
        """Saving same words adds no version."""
        use_words(alice, WORDS_4)
        client.force_login(alice)
        client.post(self.url, {"preference": "custom", "words": best_first(WORDS_4)})
        assert CustomRatingScaleVersion.objects.filter(user=alice).count() == 1

    def test_changing_words_after_rating_says_old_books_keep_their_words(self, client, alice, five_club, novel):
        """Changing words after rating says old books keep their words."""
        v1 = use_words(alice, WORDS_4)
        word_rating(five_club, novel, alice, "good", v1)
        client.force_login(alice)
        response = client.post(self.url, {"preference": "custom", "words": best_first(WORDS_5)})
        assert messages_of(response) == [
            "Saved your new words. Books you already rated keep the words and values you used then."
        ]
        assert CustomRatingScaleVersion.objects.current_for(alice).version == 2
        assert CustomRatingScaleVersion.objects.current_for(alice).words == WORDS_5

    def test_saving_the_same_new_words_again_is_a_plain_save(self, client, alice, five_club, novel):
        """The note about older books shows only when the save made a new version."""
        v1 = use_words(alice, WORDS_4)
        word_rating(five_club, novel, alice, "good", v1)
        use_words(alice, WORDS_5)
        client.force_login(alice)
        response = client.post(self.url, {"preference": "custom", "words": best_first(WORDS_5)})
        assert messages_of(response) == ["Saved your words."]
        assert CustomRatingScaleVersion.objects.filter(user=alice).count() == 2

    def test_changing_words_before_any_rating_is_a_plain_save(self, client, alice):
        """Changing words before any rating is a plain save."""
        use_words(alice, WORDS_4)
        client.force_login(alice)
        response = client.post(self.url, {"preference": "custom", "words": best_first(WORDS_5)})
        assert messages_of(response) == ["Saved your words."]

    def test_switching_away_keeps_words_for_later(self, client, alice):
        """Switching away keeps words for later."""
        v1 = use_words(alice, WORDS_4)
        client.force_login(alice)
        client.post(self.url, {"preference": "five_star", "words": [""]})
        alice.refresh_from_db()
        assert alice.rating_scale_preference == "five_star"
        assert CustomRatingScaleVersion.objects.current_for(alice) == v1
        client.post(self.url, {"preference": "custom", "words": best_first(WORDS_4)})
        assert CustomRatingScaleVersion.objects.filter(user=alice).count() == 1

    @pytest.mark.parametrize(
        ("words", "error"),
        [
            (["great"], "Use 2 to 10 words"),
            ([], "Use 2 to 10 words"),
            (["", "  ", ""], "Use 2 to 10 words"),
            ([f"w{n}" for n in range(11)], "Use 2 to 10 words"),
            (["great", "Good", "good"], "only be used once"),
            (["great", " good", "good "], "only be used once"),
            (["great", "x" * 31], "Keep each word to 30 characters"),
            (["great", "good\nbad"], "Put one word in each row"),
        ],
    )
    def test_bad_words_are_refused_and_nothing_changes(self, client, alice, words, error):
        """Bad words are refused and nothing changes."""
        client.force_login(alice)
        response = client.post(self.url, {"preference": "custom", "words": words})
        assert response.status_code == HTTPStatus.OK
        assert error in response.content.decode()
        alice.refresh_from_db()
        assert alice.rating_scale_preference == "club"
        assert not CustomRatingScaleVersion.objects.filter(user=alice).exists()

    def test_limits_are_inclusive(self):
        """Limits are inclusive."""
        data = QueryDict(mutable=True)
        data["preference"] = "custom"
        data.setlist("words", ["a", "b"])
        assert RatingScalePreferenceForm(data).is_valid()
        data.setlist("words", [f"w{n}" for n in range(10)])
        assert RatingScalePreferenceForm(data).is_valid()
        data.setlist("words", ["a", "x" * 30])
        assert RatingScalePreferenceForm(data).is_valid()

    def test_form_hands_words_over_worst_first(self):
        """The form's storage order is the reverse of what the member typed."""
        data = QueryDict(mutable=True)
        data["preference"] = "custom"
        data.setlist("words", ["gotta have it", "love it", "like it"])
        form = RatingScalePreferenceForm(data)
        assert form.is_valid()
        assert form.cleaned_data["words"] == [("gotta have it", ""), ("love it", ""), ("like it", "")]
        assert form.words_worst_first() == ["like it", "love it", "gotta have it"]
        assert form.values_worst_first() is None

    def test_unknown_choice_is_refused(self, client, alice):
        """Unknown choice is refused."""
        client.force_login(alice)
        response = client.post(self.url, {"preference": "hundred_point"})
        assert response.status_code == HTTPStatus.OK
        alice.refresh_from_db()
        assert alice.rating_scale_preference == "club"


# ============================================================================
# Rating through the book page and the current book card
# ============================================================================


class TestStarValuesPerWord:
    """Members set what each word is worth in stars; clubs convert with those values."""

    url = "/accounts/rating-scale/"

    def save(self, client, words, values):
        """Post words and star values best first, as the editor does."""
        return client.post(self.url, {"preference": "custom", "words": words, "words_values": values})

    def test_saved_values_are_stored_worst_first(self, client, alice):
        """Values typed best first are stored worst first, next to their words."""
        client.force_login(alice)
        response = self.save(client, ["gotta have it", "love it", "like it"], ["5", "4", "3"])
        assert response.status_code == HTTPStatus.FOUND
        version = CustomRatingScaleVersion.objects.current_for(alice)
        assert version.words == ["like it", "love it", "gotta have it"]
        assert version.values == [3.0, 4.0, 5.0]
        assert version.rows_best_first() == [("gotta have it", 5.0), ("love it", 4.0), ("like it", 3.0)]

    @pytest.mark.parametrize(
        ("word", "five", "ten"),
        [("like it", "3/5", "6/10"), ("love it", "4/5", "8/10"), ("gotta have it", "5/5", "10/10")],
    )
    def test_clubs_convert_with_the_values(self, five_club, alice, novel, word, five, ten):
        """A word shows as its star value in a 5-star club and twice that in a 10-point club."""
        version, _ = CustomRatingScaleVersion.objects.save_words(
            alice, ["like it", "love it", "gotta have it"], [3, 4, 5]
        )
        rating = word_rating(five_club, novel, alice, word, version)
        assert rating.display_on_scale(FIVE) == five
        assert rating.display_on_scale(TEN) == ten

    def test_half_star_values_convert_exactly(self, five_club, alice, novel):
        """Half stars stay exact: 4.5 stars is 9/10, and averages use the exact value."""
        version, _ = CustomRatingScaleVersion.objects.save_words(alice, ["meh", "yes"], [2.5, 4.5])
        rating = word_rating(five_club, novel, alice, "yes", version)
        assert rating.normalize_rating(FIVE) == 4.5
        assert rating.normalize_rating(TEN) == 9
        assert word_rating(five_club, novel, make_user("dora"), "meh", version).normalize_rating(TEN) == 5

    def test_club_average_uses_the_values(self, client, five_club, novel, alice, bob):
        """The lowest word no longer drags the average down when the member says it's worth 4 stars."""
        read_book(five_club, novel, alice)
        number_rating(five_club, novel, alice, 3, FIVE)
        version, _ = CustomRatingScaleVersion.objects.save_words(bob, ["like it", "love it"], [4, 5])
        word_rating(five_club, novel, bob, "like it", version)
        client.force_login(alice)
        response = client.get(detail_url(five_club, novel))
        assert response.context["average_rating"] == pytest.approx((3 + 4) / 2)
        assert ("bob", "4/5", "like it") in ledger(response.content.decode())

    def test_words_without_values_keep_exact_even_spacing(self, five_club, alice, novel):
        """Words saved without values keep k/n exactly, so ratings made before values existed don't change."""
        version = use_words(alice, ["like it", "love it", "gotta have it"])
        assert version.values is None
        rating = word_rating(five_club, novel, alice, "like it", version)
        assert rating.normalize_rating(FIVE) == 1 / 3 * 5
        assert rating.normalize_rating(TEN) == 1 / 3 * 10
        assert rating.display_on_scale(FIVE) == "1.7/5"
        assert version.star_values == pytest.approx([5 / 3, 10 / 3, 5])

    def test_changing_a_value_is_a_new_version_and_old_ratings_keep_theirs(self, client, five_club, novel, alice):
        """Changing only what a word is worth makes a new version; books already rated keep the old value."""
        client.force_login(alice)
        self.save(client, ["love it", "like it"], ["5", "3"])
        v1 = CustomRatingScaleVersion.objects.current_for(alice)
        old = word_rating(five_club, novel, alice, "like it", v1)
        response = self.save(client, ["love it", "like it"], ["5", "4"])
        assert messages_of(response)[-1] == (
            "Saved your new words. Books you already rated keep the words and values you used then."
        )
        v2 = CustomRatingScaleVersion.objects.current_for(alice)
        assert (v2.version, v2.values) == (2, [4.0, 5.0])
        old.refresh_from_db()
        assert old.custom_scale_version == v1
        assert old.display_on_scale(FIVE) == "3/5"

    def test_saving_the_same_values_adds_no_version(self, client, alice):
        """Saving the same words and values again changes nothing."""
        client.force_login(alice)
        self.save(client, ["love it", "like it"], ["5", "3"])
        self.save(client, ["love it", "like it"], ["5", "3.0"])
        assert CustomRatingScaleVersion.objects.filter(user=alice).count() == 1

    def test_setting_values_on_evenly_spaced_words_is_a_new_version(self, client, five_club, novel, alice):
        """Words saved without values get a new version once values are set; their old ratings keep k/n."""
        v1 = use_words(alice, ["like it", "love it", "gotta have it"])
        old = word_rating(five_club, novel, alice, "like it", v1)
        client.force_login(alice)
        self.save(client, ["gotta have it", "love it", "like it"], ["5", "4", "3"])
        assert CustomRatingScaleVersion.objects.current_for(alice).version == 2
        old.refresh_from_db()
        assert old.display_on_scale(FIVE) == "1.7/5"

    def test_stale_page_after_a_value_change_saves_nothing(self, client, five_club, novel, alice, bob):
        """A card drawn before a value change can't save on the new values."""
        CustomRatingScaleVersion.objects.save_words(bob, ["like it", "love it"], [3, 5])
        use_preference(bob, User.RatingScalePreference.CUSTOM)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        drawn_on = page_scale(bob, five_club, card=True)
        CustomRatingScaleVersion.objects.save_words(bob, ["like it", "love it"], [4, 5])
        patch_card(client, five_club, "1", drawn_on)
        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    @pytest.mark.parametrize(
        ("values", "error"),
        [
            (["5", "3.3"], "half a star to 5 stars"),
            (["5", "0"], "half a star to 5 stars"),
            (["5.5", "3"], "half a star to 5 stars"),
            (["5", "-1"], "half a star to 5 stars"),
            (["5", "abc"], "half a star to 5 stars"),
            (["5", "nan"], "half a star to 5 stars"),
            (["inf", "3"], "half a star to 5 stars"),
            (["5", ""], "half a star to 5 stars"),
            (["3", "5"], "more stars than the word below it"),
            (["4", "4"], "more stars than the word below it"),
        ],
    )
    def test_bad_values_are_refused_and_nothing_changes(self, client, alice, values, error):
        """Values must be half stars from 0.5 to 5, falling from the top word down."""
        client.force_login(alice)
        response = self.save(client, ["love it", "like it"], values)
        assert response.status_code == HTTPStatus.OK
        assert error in response.content.decode()
        assert not CustomRatingScaleVersion.objects.filter(user=alice).exists()

    def test_lowest_and_highest_values_are_allowed(self, client, alice):
        """Half a star and 5 stars are both allowed, and ten words fit exactly."""
        client.force_login(alice)
        words = [f"w{n}" for n in range(10, 0, -1)]
        values = [str(n / 2) for n in range(10, 0, -1)]
        assert self.save(client, words, values).status_code == HTTPStatus.FOUND
        assert CustomRatingScaleVersion.objects.current_for(alice).values == [n / 2 for n in range(1, 11)]

    def test_a_values_row_without_a_word_is_ignored(self, client, alice):
        """A spare row with a value but no word is dropped with its value."""
        client.force_login(alice)
        response = self.save(client, ["love it", "like it", ""], ["5", "3", "1"])
        assert response.status_code == HTTPStatus.FOUND
        assert CustomRatingScaleVersion.objects.current_for(alice).values == [3.0, 5.0]

    @pytest.mark.parametrize(
        "values",
        [[3], [3, 4, 5], [0, 5], [3, 5.5], [5, 3], [4, 4], [True, 5], ["3", 5], [float("nan"), 5]],
    )
    def test_model_refuses_bad_values_from_any_code_path(self, alice, values):
        """The model checks values on every save, not just the settings page."""
        with pytest.raises(ValidationError):
            CustomRatingScaleVersion.objects.save_words(alice, ["like it", "love it"], values)

    @pytest.mark.parametrize("count", range(2, 11))
    def test_even_prefill_is_half_stars_rising_to_five(self, count):
        """The editor's starting values are half stars, rising, with the top word at 5."""
        values = CustomRatingScaleVersion.even_star_values(count)
        assert len(values) == count
        assert values[-1] == 5
        assert all(value * 2 == int(value * 2) and value > 0 for value in values)
        assert all(lower < higher for lower, higher in itertools.pairwise(values))
        assert CustomRatingScaleVersion(words=[f"w{n}" for n in range(count)], values=values, user=None).values

    def test_even_prefill_for_the_demo_words(self):
        """Three words start at 1.5, 3.5 and 5 stars; four at 1.5, 2.5, 4 and 5."""
        assert CustomRatingScaleVersion.even_star_values(3) == [1.5, 3.5, 5.0]
        assert CustomRatingScaleVersion.even_star_values(4) == [1.5, 2.5, 4.0, 5.0]

    def test_editor_shows_each_words_value(self, client, alice):
        """Each row's star picker has the word's value selected, with half-star options from 5 down."""
        CustomRatingScaleVersion.objects.save_words(alice, ["like it", "love it", "gotta have it"], [3, 4, 5])
        use_preference(alice, User.RatingScalePreference.CUSTOM)
        client.force_login(alice)
        page = client.get(self.url).content.decode()
        html = page.split("<template", 1)[0]
        assert re.findall(r'<option value="([\d.]+)" selected>', html) == ["5", "4", "3"]
        first_select = re.search(r'<select name="words_values".*?</select>', html, re.DOTALL)
        assert first_select
        assert re.findall(r'<option value="([\d.]+)"', first_select.group(0)) == [
            str(n / 2).removesuffix(".0") for n in range(10, 0, -1)
        ]
        assert "How clubs see your saved words" in page
        assert "6/10" in page

    def test_spare_row_has_no_value_until_picked(self, client, alice):
        """Without JavaScript the spare row's picker starts empty, so it can't add a word by accident."""
        CustomRatingScaleVersion.objects.save_words(alice, ["like it", "love it"], [3, 5])
        client.force_login(alice)
        html = client.get(self.url).content.decode().split("<template", 1)[0]
        assert html.count('<option value="" selected>Pick</option>') == 1

    def test_refused_values_come_back_as_picked(self, client, alice):
        """When a save is refused, each row keeps the value the member picked."""
        client.force_login(alice)
        html = self.save(client, ["love it", "like it"], ["3", "5"]).content.decode().split("<template", 1)[0]
        assert re.findall(r'<option value="([\d.]+)" selected>', html) == ["3", "5"]


class TestStarValueReviewFixes:
    """Fixes from the two data-safety reviews of star values."""

    url = "/accounts/rating-scale/"

    def save(self, client, words, values):
        """Post words and star values best first, as the editor does."""
        return client.post(self.url, {"preference": "custom", "words": words, "words_values": values})

    @pytest.mark.parametrize("value", ["1e999999999", "1e999999", "1e-999999999", "9" * 5000, "0.5" + "0" * 50])
    def test_odd_numbers_are_refused_quickly_without_an_error_page(self, client, alice, value):
        """Huge or tiny exponents can't crash the page or tie it up; they're refused like any bad value."""
        client.force_login(alice)
        started = time.monotonic()
        response = self.save(client, ["love it", "like it"], ["5", value])
        assert time.monotonic() - started < 5
        assert response.status_code == HTTPStatus.OK
        assert "half a star to 5 stars" in response.content.decode()
        assert not CustomRatingScaleVersion.objects.filter(user=alice).exists()

    def test_saving_evenly_spaced_words_unchanged_keeps_them_exact(self, client, alice):
        """Posting the editor back as shown (rounded half stars) doesn't turn even spacing into new values."""
        v1 = use_words(alice, WORDS_4)
        client.force_login(alice)
        page = client.get(self.url)
        rows = page.context["form"].initial["words"]
        response = self.save(client, [word for word, _ in rows], [str(stars) for _, stars in rows])
        assert messages_of(response)[-1] == "Saved your words."
        assert CustomRatingScaleVersion.objects.current_for(alice) == v1
        assert CustomRatingScaleVersion.objects.current_for(alice).values is None

    def test_evenly_spaced_words_get_a_note_on_the_settings_page(self, client, alice):
        """The page explains why the table can show values between half stars."""
        use_words(alice, WORDS_4)
        client.force_login(alice)
        assert "Your saved words are spaced evenly" in client.get(self.url).content.decode()

    @pytest.mark.parametrize(
        "words",
        [
            ["good", "good\u200b"],
            ["Good", "\uff47\uff4f\uff4f\uff44"],
            ["caf\u00e9", "cafe\u0301"],
        ],
    )
    def test_look_alike_words_count_as_repeats(self, client, alice, words):
        """Words that only differ by invisible characters or another form of the same letters are repeats."""
        client.force_login(alice)
        response = self.save(client, words, ["5", "3"])
        assert "only be used once" in response.content.decode()
        assert not CustomRatingScaleVersion.objects.filter(user=alice).exists()

    @pytest.mark.parametrize("word", ["\u200b", "\u0301", "\u200b\u0301 "])
    def test_words_you_cant_see_are_refused(self, client, alice, word):
        """A word made only of invisible characters or accent marks would leave a blank rating button."""
        client.force_login(alice)
        response = self.save(client, ["love it", word], ["5", "3"])
        assert response.status_code == HTTPStatus.OK
        assert not CustomRatingScaleVersion.objects.filter(user=alice).exists()

    def test_the_model_refuses_invisible_and_look_alike_words(self, alice):
        """The same checks hold for every code path, not only the settings page."""
        with pytest.raises(ValidationError):
            CustomRatingScaleVersion.objects.save_words(alice, ["\u200b", "x"])
        with pytest.raises(ValidationError):
            CustomRatingScaleVersion.objects.save_words(alice, ["good", "good\u200b"])

    def test_words_are_stored_in_one_normal_form(self, client, alice):
        """A word typed with a decomposed accent is stored in its composed form, without invisible characters."""
        client.force_login(alice)
        self.save(client, ["cafe\u0301\u200b", "ok"], ["5", "3"])
        assert CustomRatingScaleVersion.objects.current_for(alice).words == ["ok", "caf\u00e9"]

    def test_a_very_long_word_is_cut_short_in_the_error(self, client, alice):
        """The error quotes only the start of a too-long word."""
        client.force_login(alice)
        html = self.save(client, ["x" * 5000, "ok"], ["5", "3"]).content.decode()
        error = re.search(r'role="alert">([^<]*Keep each word[^<]*)<', html)
        assert error
        assert "x" * 31 not in error.group(1)

    def test_the_model_refuses_values_between_half_stars(self, alice):
        """Only half stars can be saved, from any code path."""
        with pytest.raises(ValidationError):
            CustomRatingScaleVersion.objects.save_words(alice, ["like it", "love it"], [3.3, 5])

    def test_bad_stored_values_fall_back_to_even_spacing(self, five_club, novel, alice):
        """Values a bulk update left unusable can't break club pages: the words convert as evenly spaced."""
        version = use_words(alice, WORDS_4)
        rating = word_rating(five_club, novel, alice, "good", version)
        CustomRatingScaleVersion.objects.filter(pk=version.pk).update(values=[1, 2])
        rating = BookClubRating.objects.get(pk=rating.pk)
        assert rating.normalize_rating(FIVE) == 3 / 4 * 5
        assert rating.custom_scale_version.rows_best_first()[0] == ("great", 5.0)

    def test_a_row_without_a_value_comes_back_as_pick(self, client, alice):
        """Without JavaScript, a word left without a value comes back asking for one, not set to 5 stars."""
        client.force_login(alice)
        page = self.save(client, ["love it", "like it"], ["5", ""]).content.decode()
        assert "half a star to 5 stars" in page
        html = page.split("<template", 1)[0]
        second = re.findall(r'<select name="words_values".*?</select>', html, re.DOTALL)[1]
        assert '<option value="" selected>Pick</option>' in second


class TestRatingOnTheBookPage:
    """POST to the book page saves the rating on the member's scale."""

    def test_rate_in_words(self, client, five_club, novel, bob):
        """Rate in words."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=five_club.memberships.first().user)
        client.force_login(bob)

        response = client.post(rate_url(five_club, novel), {"rating": "3", "scale": page_scale(bob, five_club)})

        assert response.status_code == HTTPStatus.FOUND
        assert messages_of(response) == ["Rated 'The Novel' good!"]
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert (rating.rating, rating.rating_scale, rating.custom_scale_version) == (3, CUSTOM, version)
        assert rating.is_historical is False

    @pytest.mark.parametrize("value", ["0", "5", "2.5", "good"])
    def test_value_off_the_words_saves_nothing(self, client, five_club, novel, alice, bob, value):
        """Value off the words saves nothing."""
        use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        response = client.post(rate_url(five_club, novel), {"rating": value, "scale": page_scale(bob, five_club)})
        assert messages_of(response) == ["Please pick one of your words."]
        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_number_preference_in_a_club_with_another_scale(self, client, ten_club, novel, alice, bob):
        """Number preference in a club with another scale."""
        use_preference(bob, User.RatingScalePreference.FIVE_STAR)
        ten_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        response = client.post(rate_url(ten_club, novel), {"rating": "4.5", "scale": page_scale(bob, ten_club)})
        assert messages_of(response) == ["Rated 'The Novel' 4.5/5!"]
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert (rating.rating, rating.rating_scale) == (4.5, FIVE)
        assert rating.display_on_scale(TEN) == "9/10"

    def test_star_value_too_high_for_five_star_preference(self, client, ten_club, novel, alice, bob):
        """On 5 stars, 8 is refused even though the club itself rates out of 10."""
        use_preference(bob, User.RatingScalePreference.FIVE_STAR)
        ten_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        client.post(rate_url(ten_club, novel), {"rating": "8", "scale": page_scale(bob, ten_club)})
        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_same_word_again_is_unchanged(self, client, five_club, novel, alice, bob):
        """Same word again is unchanged."""
        use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        client.post(rate_url(five_club, novel), {"rating": "3", "scale": page_scale(bob, five_club)})
        response = client.post(rate_url(five_club, novel), {"rating": "3", "scale": page_scale(bob, five_club)})
        assert messages_of(response)[-1] == "Your rating for 'The Novel' is already good"

    def test_rerate_on_newer_words_moves_the_rating_to_them(self, client, five_club, novel, alice, bob):
        """Re-rating is a fresh pick, so it is saved on the member's current words."""
        v1 = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        client.post(
            rate_url(five_club, novel), {"rating": "3", "scale": page_scale(bob, five_club)}
        )  # good of 4 = 3.75/5
        v2 = use_words(bob, WORDS_5)

        response = client.post(
            rate_url(five_club, novel), {"rating": "3", "scale": page_scale(bob, five_club)}
        )  # good of 5 = 3/5

        assert messages_of(response)[-1] == "Updated your rating for 'The Novel' to good!"
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert rating.custom_scale_version == v2
        assert rating.custom_scale_version != v1
        assert rating.normalize_rating(FIVE) == pytest.approx(3.0)

    def test_rerate_from_words_to_stars_and_back(self, client, five_club, novel, alice, bob):
        """Rerate from words to stars and back."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        client.post(rate_url(five_club, novel), {"rating": "4", "scale": page_scale(bob, five_club)})

        use_preference(bob, User.RatingScalePreference.CLUB)
        client.post(rate_url(five_club, novel), {"rating": "2.5", "scale": page_scale(bob, five_club)})
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert (rating.rating, rating.rating_scale, rating.custom_scale_version) == (2.5, FIVE, None)

        use_preference(bob, User.RatingScalePreference.CUSTOM)
        client.post(rate_url(five_club, novel), {"rating": "1", "scale": page_scale(bob, five_club)})
        rating.refresh_from_db()
        assert (rating.rating, rating.rating_scale, rating.custom_scale_version) == (1, CUSTOM, version)
        assert rating.rating_display == "bad"

    def test_book_page_picks_the_word_on_the_same_words(self, client, five_club, novel, alice, bob):
        """The book page shows the words to tap, with the member's word picked and saved as its signal."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        word_rating(five_club, novel, bob, "great", version)
        client.force_login(bob)
        response = client.get(detail_url(five_club, novel))
        html = response.content.decode()
        assert response.context["rate_form"].initial["rating"] == 4
        assert "You rated this book <strong>great</strong>" in html
        match = re.search(r'id="book-rating".*?</form>', html, re.DOTALL)
        assert match
        form = match.group(0)
        assert 'data-signals:rating="4"' in form
        assert re.findall(r'value="(\d+)"\s+checked', form) == ["4"]
        assert re.findall(r"<span>([^<]+)</span>", form) == best_first(WORDS_4)

    def test_book_page_starts_empty_after_words_change(self, client, five_club, novel, alice, bob):
        """After the words change, the book page shows the new words with nothing picked."""
        v1 = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        word_rating(five_club, novel, bob, "great", v1)
        use_words(bob, WORDS_5)
        client.force_login(bob)
        response = client.get(detail_url(five_club, novel))
        html = response.content.decode()
        assert response.context["rate_form"].initial == {}
        assert "You rated this book <strong>great</strong>" in html
        assert 'data-signals:rating=""' in html  # so tapping a word saves it rather than clearing
        picker = re.search(r'id="book-rating".*?</form>', html, re.DOTALL)
        assert picker
        assert re.findall(r"<span>([^<]+)</span>", picker.group(0)) == best_first(WORDS_5)


class TestRatingWindowAndLateRatings:
    """Words follow the same rating window, late-rating (*) and voting rules as stars."""

    def test_rerate_allowed_until_a_day_after_the_meeting(self, client, five_club, novel, memoir, alice, bob):
        """Rerate allowed until a day after the meeting."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        five_club.set_current_book(book=memoir, set_by_user=alice)  # novel is now the previous book
        meeting = Meeting.objects.create(
            book_club=five_club, book=novel, in_charge_user=alice, meeting_at=timezone.now() - timedelta(hours=12)
        )
        word_rating(five_club, novel, bob, "bad", version)
        client.force_login(bob)

        client.post(rate_url(five_club, novel), {"rating": "4", "scale": page_scale(bob, five_club)})
        assert BookClubRating.objects.get(book=novel, rated_by_user=bob).rating_display == "great"

        meeting.meeting_at = timezone.now() - timedelta(days=2)
        meeting.save()
        response = client.post(rate_url(five_club, novel), {"rating": "2", "scale": page_scale(bob, five_club)})
        assert messages_of(response)[-1] == "'The Novel' is no longer open for ratings."
        assert BookClubRating.objects.get(book=novel, rated_by_user=bob).rating_display == "great"

    def test_late_word_rating_is_marked_and_counts_in_the_average(self, client, five_club, novel, alice, bob):
        """Late word rating is marked and counts in the average."""
        third, fourth = Book.objects.create(title="Third"), Book.objects.create(title="Fourth")
        for current in (novel, third, fourth):
            five_club.set_current_book(book=current, set_by_user=alice)
        BookClubCurrentBookHistory.objects.filter(book_club=five_club, book=novel).update(
            closed_at=timezone.now() - timedelta(days=30)
        )
        number_rating(five_club, novel, alice, 2)
        version = use_words(bob, WORDS_4)
        client.force_login(bob)

        response = client.post(rate_url(five_club, novel), {"rating": "4", "scale": page_scale(bob, five_club)})

        assert messages_of(response) == ["Rated 'The Novel' great!"]
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert rating.is_historical is True
        assert rating.custom_scale_version == version
        page = client.get(detail_url(five_club, novel))
        assert page.context["average_rating"] == pytest.approx(3.5)  # (2 + 5) / 2
        html = page.content.decode()
        assert ("bob", "5/5", "great") in ledger(html)
        assert '5/5<span title="Rated after the club finished the book">*</span>' in html

    @pytest.mark.parametrize("is_historical", [True, False])
    def test_only_window_word_ratings_count_toward_x_of_y(self, five_club, novel, memoir, alice, bob, is_historical):
        """Late ratings don't count toward "rated X of the last Y", in words just like in stars."""
        current = Book.objects.create(title="Current")
        read_book(five_club, novel, alice)
        read_book(five_club, memoir, alice)
        five_club.set_current_book(book=current, set_by_user=alice)
        version = use_words(bob, WORDS_4)
        word_rating(five_club, current, bob, "good", version)
        word_rating(five_club, novel, bob, "okay", version, is_historical=is_historical)
        config = five_club.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.READ_X_OF_Y
        config.voting_permission_x = 2
        config.voting_permission_y = 3
        config.save()

        allowed, _reason = five_club.can_user_vote(bob)

        assert allowed is (not is_historical)


class TestRatingOnTheCurrentBookCard:
    """The card on the club overview rates on the member's scale and saves with PATCH."""

    def test_card_shows_word_buttons(self, client, five_club, novel, alice, bob):
        """Card shows word buttons."""
        use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        html = client.get(reverse("book_club_detail", kwargs={"book_club_id": five_club.id})).content.decode()
        match = re.search(r'id="reading-status".*?</form>', html, re.DOTALL)
        assert match
        card = match.group(0)
        assert re.findall(r"<span>([^<]+)</span>", card) == best_first(WORDS_4)
        assert "Change them" in card

    def test_patch_saves_word_and_repeats_are_unchanged(self, client, five_club, novel, alice, bob):
        """Patch saves word and repeats are unchanged."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)

        first = patch_card(client, five_club, "2", page_scale(bob, five_club, card=True))
        assert "Rated 'The Novel' okay!" in messages_of(first)
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert (rating.rating, rating.custom_scale_version) == (2, version)

        again = patch_card(client, five_club, "2", page_scale(bob, five_club, card=True))
        assert "Your rating for 'The Novel' is already okay" in messages_of(again)

        changed = patch_card(client, five_club, "4", page_scale(bob, five_club, card=True))
        assert "Updated your rating for 'The Novel' to great!" in messages_of(changed)

    def test_patch_off_the_words_saves_nothing(self, client, five_club, novel, alice, bob):
        """Patch off the words saves nothing."""
        use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        response = patch_card(client, five_club, "9", page_scale(bob, five_club, card=True))
        assert "Please pick one of your words." in messages_of(response)
        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_delete_clears_a_word_rating(self, client, five_club, novel, alice, bob):
        """Delete clears a word rating."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        word_rating(five_club, novel, bob, "okay", version)
        client.force_login(bob)
        client.delete(card_url(BookClub.objects.get(id=five_club.id)))
        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_card_prefills_word_on_same_words(self, client, five_club, novel, alice, bob):
        """Card prefills word on same words."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        word_rating(five_club, novel, bob, "good", version)
        client.force_login(bob)
        response = client.get(reverse("book_club_detail", kwargs={"book_club_id": five_club.id}))
        html = response.content.decode()
        assert response.context["rate_form"].initial["rating"] == 3
        assert response.context["user_rating_on_other_scale"] is False
        assert 'data-signals:rating="3.0"' in html
        assert "from your earlier scale" not in html

    def test_card_after_words_change_shows_old_word_and_does_not_prefill(self, client, five_club, novel, alice, bob):
        """The card says what they rated before; its value starts empty so picking a word saves, not clears."""
        v1 = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        word_rating(five_club, novel, bob, "good", v1)
        v2 = use_words(bob, WORDS_5)
        client.force_login(bob)
        response = client.get(reverse("book_club_detail", kwargs={"book_club_id": five_club.id}))
        html = response.content.decode()
        assert response.context["user_rating_on_other_scale"] is True
        assert response.context["rate_form"].initial["rating"] is None
        assert "Your rating so far is “good”, from your earlier scale." in html
        assert 'data-signals:rating=""' in html

        patch_card(client, five_club, "3", page_scale(bob, five_club, card=True))
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert rating.custom_scale_version == v2

    def test_ten_point_card_starts_empty_for_a_rating_on_another_scale(self, client, five_club, novel, alice, bob):
        """A member who moved to 10 points after rating 4/5 sees an empty number box and the earlier rating."""
        five_club.set_current_book(book=novel, set_by_user=alice)
        number_rating(five_club, novel, bob, 4, FIVE)
        use_preference(bob, User.RatingScalePreference.TEN_POINT)
        client.force_login(bob)
        response = client.get(reverse("book_club_detail", kwargs={"book_club_id": five_club.id}))
        html = response.content.decode()
        assert response.context["user_rating_scale_type"] == TEN
        assert response.context["user_rating_on_other_scale"] is True
        assert 'data-signals:rating=""' in html
        assert "Your rating so far is “4/5”, from your earlier scale." in html

    def test_club_follower_patch_keeps_the_scale_the_card_shows(self, client, five_club, novel, alice, bob):
        """A member following the club who rated 7/10 before the club moved to stars still sees and saves 10 points."""
        five_club.set_current_book(book=novel, set_by_user=alice)
        number_rating(five_club, novel, bob, 7, TEN)
        client.force_login(bob)
        page = client.get(reverse("book_club_detail", kwargs={"book_club_id": five_club.id}))
        assert page.context["user_rating_scale_type"] == TEN

        patch_card(client, five_club, "8", page_scale(bob, five_club, card=True))
        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert (rating.rating, rating.rating_scale) == (8, TEN)

    def test_previous_book_line_shows_the_word(self, client, five_club, novel, memoir, alice, bob):
        """Previous book line shows the word."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        five_club.set_current_book(book=memoir, set_by_user=alice)
        word_rating(five_club, novel, bob, "great", version)
        client.force_login(bob)
        html = client.get(reverse("book_club_detail", kwargs={"book_club_id": five_club.id})).content.decode()
        assert "Your rating: great" in html


# ============================================================================
# Clubs showing ratings made on mixed scales
# ============================================================================


class TestClubsConvertMixedScales:
    """Each club shows and averages every rating on its own scale."""

    @pytest.fixture
    def mixed_ratings(self, five_club, novel, alice, bob, carol):
        """Alice 4.5 stars, bob 6/10, carol "good" of four words, dave didn't read."""
        read_book(five_club, novel, alice)
        number_rating(five_club, novel, alice, 4.5, FIVE)
        number_rating(five_club, novel, bob, 6, TEN)
        version = use_words(carol, WORDS_4)
        word_rating(five_club, novel, carol, "good", version)
        dave = make_user("dave")
        five_club.add_member(user=dave, added_by_user=alice)
        BookClubRating.objects.create(book_club=five_club, book=novel, rated_by_user=dave, rating=None)
        return five_club

    def test_book_page_on_five_stars(self, client, mixed_ratings, novel, alice):
        """Book page on five stars."""
        client.force_login(alice)
        response = client.get(detail_url(mixed_ratings, novel))
        assert response.context["average_rating"] == pytest.approx((4.5 + 3 + 3.75) / 3)
        assert response.context["max_rating_value"] == 5
        html = response.content.decode()
        assert "3.8/5" in html  # the average, shown to one decimal
        rows = ledger(html)
        assert rows[:3] == [("alice", "4.5/5", ""), ("carol", "3.8/5", "good"), ("bob", "3/5", "6/10")]
        assert rows[3][0] == "dave"

    def test_same_ratings_after_the_club_moves_to_ten_points(self, client, mixed_ratings, novel, alice):
        """Same ratings after the club moves to ten points."""
        club = set_club_scale(mixed_ratings, TEN)
        client.force_login(alice)
        response = client.get(detail_url(club, novel))
        assert response.context["average_rating"] == pytest.approx((9 + 6 + 7.5) / 3)
        assert response.context["max_rating_value"] == 10
        assert ledger(response.content.decode())[:3] == [
            ("alice", "9/10", "4.5/5"),
            ("carol", "7.5/10", "good"),
            ("bob", "6/10", ""),
        ]

    def test_order_follows_converted_value_not_raw_number(self, client, five_club, novel, alice, bob, carol):
        """Raw numbers would put bob's 6 (of 10) first; converted, carol's top word is highest."""
        read_book(five_club, novel, alice)
        number_rating(five_club, novel, alice, 4.5, FIVE)
        number_rating(five_club, novel, bob, 6, TEN)
        version = use_words(carol, ["no", "yes"])
        word_rating(five_club, novel, carol, "yes", version)
        client.force_login(alice)
        rows = ledger(client.get(detail_url(five_club, novel)).content.decode())
        assert [r[0] for r in rows] == ["carol", "alice", "bob"]

    def test_equal_converted_values_list_newest_first(self, client, five_club, novel, alice, bob, carol):
        """An older 8/10 and a newer 4/5 are the same on the club's scale, so the newer one comes first."""
        read_book(five_club, novel, alice)
        older = number_rating(five_club, novel, bob, 8, TEN)
        BookClubRating.objects.filter(id=older.id).update(created_at=timezone.now() - timedelta(days=3))
        number_rating(five_club, novel, carol, 4, FIVE)
        client.force_login(alice)
        rows = ledger(client.get(detail_url(five_club, novel)).content.decode())
        assert [(r[0], r[1]) for r in rows] == [("carol", "4/5"), ("bob", "4/5")]

    def test_reading_history_lists_club_and_own_values(self, mixed_ratings, novel):
        """Reading history lists club and own values."""
        entry = mixed_ratings.get_reading_history()[0]
        by_user = {r["user"].username: r for r in entry["ratings"]}
        assert by_user["carol"]["rating_display"] == "3.8/5"
        assert by_user["carol"]["own_rating_display"] == "good"
        assert by_user["bob"]["rating_display"] == "3/5"
        assert by_user["bob"]["own_rating_display"] == "6/10"
        assert by_user["dave"]["rating_display"] == "Didn't read"
        assert entry["average_rating"] == pytest.approx((4.5 + 3 + 3.75) / 3)

    def test_books_list_shows_your_own_word_next_to_the_club_average(self, client, mixed_ratings, carol):
        """Books list shows your own word next to the club average."""
        client.force_login(carol)
        response = client.get(reverse("book_club_books_list", kwargs={"book_club_id": mixed_ratings.id}))
        html = response.content.decode()
        assert response.context["reading_history"][0]["user_rating_display"] == "good"
        assert re.search(r">good<.*?\(3\.8/5 avg\)", html, re.DOTALL)

    def test_same_word_rating_in_two_clubs(self, client, five_club, ten_club, novel, alice, carol):
        """Same word rating in two clubs."""
        version = use_words(carol, WORDS_4)
        for club in (five_club, ten_club):
            read_book(club, novel, alice)
            word_rating(club, novel, carol, "good", version)
        client.force_login(alice)
        assert ("carol", "3.8/5", "good") in ledger(client.get(detail_url(five_club, novel)).content.decode())
        assert ("carol", "7.5/10", "good") in ledger(client.get(detail_url(ten_club, novel)).content.decode())

    def test_club_stats_average_each_member_over_changed_words(
        self, five_club, novel, memoir, poems, alice, bob, carol
    ):
        """Carol rated "good" on 4 words, then "amazing" and "bad" on 5 words; each keeps its own meaning."""
        for book in (novel, memoir, poems):
            read_book(five_club, book, alice)
        v1 = use_words(carol, WORDS_4)
        word_rating(five_club, novel, carol, "good", v1)  # 3.75
        v2 = use_words(carol, WORDS_5)
        word_rating(five_club, memoir, carol, "amazing", v2)  # 5
        word_rating(five_club, poems, carol, "bad", v2)  # 1
        number_rating(five_club, novel, bob, 8, TEN)  # 4
        number_rating(five_club, memoir, bob, 3, FIVE)  # 3

        stats = five_club.get_club_stats()
        averages = {row["user"].username: row["average_rating"] for row in stats["average_rating_per_user"]}
        assert averages["carol"] == pytest.approx((3.75 + 5 + 1) / 3)
        assert averages["bob"] == pytest.approx((4 + 3) / 2)

        on_ten = set_club_scale(five_club, TEN).get_club_stats()
        averages = {row["user"].username: row["average_rating"] for row in on_ten["average_rating_per_user"]}
        assert averages["carol"] == pytest.approx((7.5 + 10 + 2) / 3)

    def test_history_over_time(self, client, five_club, novel, memoir, poems, alice, bob, carol):
        """A year of changes: the club switches scale twice and carol changes her words twice.

        Every rating keeps what was entered; every page converts to whatever the club uses now.
        """
        # Spring: 5-star club, carol on four words
        read_book(five_club, novel, alice)
        v1 = use_words(carol, WORDS_4)
        word_rating(five_club, novel, carol, "great", v1)
        number_rating(five_club, novel, bob, 3.5)
        # Summer: the club moves to 10 points; carol adds "amazing"
        club = set_club_scale(five_club, TEN)
        read_book(club, memoir, alice)
        v2 = use_words(carol, WORDS_5)
        word_rating(club, memoir, carol, "great", v2)  # 4 of 5 = 8/10
        number_rating(club, memoir, bob, 9, TEN)
        # Autumn: carol drops back to three words; the club goes back to stars
        v3 = use_words(carol, ["bad", "good", "great"])
        club = set_club_scale(club, FIVE)
        read_book(club, poems, alice)
        word_rating(club, poems, carol, "good", v3)  # 2 of 3
        use_preference(bob, User.RatingScalePreference.TEN_POINT)
        number_rating(club, poems, bob, 5, TEN)

        assert [v.version for v in CustomRatingScaleVersion.objects.filter(user=carol).order_by("version")] == [1, 2, 3]
        stored = {
            r.book.title: (r.rating, r.rating_display)
            for r in BookClubRating.objects.filter(rated_by_user=carol).select_related("book")
        }
        assert stored == {"The Novel": (4, "great"), "The Memoir": (4, "great"), "The Poems": (2, "good")}

        client.force_login(alice)
        expected = {
            novel: (("carol", "5/5", "great"), (5 + 3.5) / 2),
            memoir: (("carol", "4/5", "great"), (4 + 4.5) / 2),
            poems: (("carol", "3.3/5", "good"), (10 / 3 + 2.5) / 2),
        }
        for book, (row, average) in expected.items():
            response = client.get(detail_url(club, book))
            assert row in ledger(response.content.decode())
            assert response.context["average_rating"] == pytest.approx(average)

        club = set_club_scale(club, TEN)
        response = client.get(detail_url(club, memoir))
        assert ("carol", "8/10", "great") in ledger(response.content.decode())
        assert response.context["average_rating"] == pytest.approx((8 + 9) / 2)

    def test_suggester_ranking_uses_converted_ratings(self, five_club, novel, memoir, alice, carol):
        """Suggester ranking uses converted ratings."""
        for book in (novel, memoir):
            read_book(five_club, book, alice)
        version = use_words(carol, ["no", "yes"])
        word_rating(five_club, novel, carol, "yes", version)
        word_rating(five_club, memoir, carol, "no", version)
        ranking = five_club.get_user_ranking_by_suggester(carol)
        ratings = [b["rating"] for s in ranking["suggesters"] for b in s["books"]]
        assert all(r in (5, 2.5) for r in ratings if r is not None)


class TestPersonalPagesShowOwnWords:
    """My Ratings and shared reads on a profile show the words the member entered."""

    def test_my_ratings(self, client, five_club, ten_club, novel, alice, carol):
        """My ratings."""
        version = use_words(carol, WORDS_4)
        read_book(five_club, novel, alice)
        read_book(ten_club, novel, alice)
        word_rating(five_club, novel, carol, "good", version)
        word_rating(ten_club, novel, carol, "bad", version)
        client.force_login(carol)
        html = client.get(reverse("user_ratings")).content.decode()
        assert re.search(r"fa-star fa-sm\"></i>\s*good", html)
        assert re.search(r"fa-star fa-sm\"></i>\s*bad", html)

    def test_profile_read_together(self, client, five_club, novel, alice, carol):
        """Profile read together."""
        version = use_words(carol, WORDS_4)
        read_book(five_club, novel, alice)
        word_rating(five_club, novel, carol, "great", version)
        number_rating(five_club, novel, alice, 4)
        client.force_login(alice)
        html = client.get(reverse("public_profile", kwargs={"username": "carol"})).content.decode()
        assert ">great<" in html
        assert ">4/5<" in html


class TestSeedData:
    """The seed command gives one member two versions of their own words."""

    def test_custom_word_member(self, five_club, novel, memoir, alice, bob):
        """The seeded member rates in "like it, love it, gotta have it", with older books on an earlier version."""
        for book in (novel, memoir):
            read_book(five_club, book, alice)
            number_rating(five_club, book, alice, 4)
            number_rating(five_club, book, bob, 5 if book == memoir else 2)

        member = give_member_own_words(five_club, alice)

        assert member == bob
        bob.refresh_from_db()
        assert bob.rating_scale_preference == "custom"
        older = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        newer = BookClubRating.objects.get(book=memoir, rated_by_user=bob)
        assert CustomRatingScaleVersion.objects.current_for(bob).words == ["like it", "love it", "gotta have it"]
        assert CustomRatingScaleVersion.objects.current_for(bob).values == [3.0, 4.0, 5.0]
        assert (older.custom_scale_version.version, older.rating_display) == (1, "like it")  # 2/5 -> 1 of 2 words
        assert (newer.custom_scale_version.version, newer.rating_display) == (2, "gotta have it")
        assert BookClubRating.objects.get(book=novel, rated_by_user=alice).rating_scale == FIVE


# ============================================================================
# Review fixes: stale pages, model guards, migration undo, deploy safety
# ============================================================================


class TestStalePagesSaveNothing:
    """A rating page sends the scale it was drawn on; if that scale changed since, nothing is saved."""

    def test_words_changed_in_another_tab(self, client, five_club, novel, alice, bob):
        """Card drawn on 4 words; words grow to 10 elsewhere; tapping "good" (3) must not save word 3 of 10."""
        use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        drawn_on = page_scale(bob, five_club, card=True)
        use_words(bob, [f"w{n}" for n in range(1, 11)])

        response = patch_card(client, five_club, "3", drawn_on)

        assert "Your rating scale changed, so nothing was saved. Please pick your rating again." in messages_of(
            response
        )
        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_stars_page_after_switching_to_words(self, client, five_club, novel, alice, bob):
        """Card drawn on stars; member switches to words elsewhere; tapping 4 stars must not save the top word."""
        CustomRatingScaleVersion.objects.save_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        drawn_on = page_scale(bob, five_club, card=True)
        use_preference(bob, User.RatingScalePreference.CUSTOM)

        patch_card(client, five_club, "4", drawn_on)

        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_words_page_after_switching_to_ten_points(self, client, five_club, novel, alice, bob):
        """Book page drawn on words; member switches to 10 points; posting "great" (4) must not save 4/10."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        word_rating(five_club, novel, bob, "okay", version)
        client.force_login(bob)
        drawn_on = page_scale(bob, five_club)
        use_preference(bob, User.RatingScalePreference.TEN_POINT)

        client.post(rate_url(five_club, novel), {"rating": "4", "scale": drawn_on})

        rating = BookClubRating.objects.get(book=novel, rated_by_user=bob)
        assert (rating.rating, rating.rating_scale, rating.rating_display) == (2, CUSTOM, "okay")

    @pytest.mark.parametrize("on_card", [True, False])
    def test_club_switches_scale_while_page_is_open(self, client, five_club, novel, alice, bob, on_card):
        """A club member following the club has a 5-star page open when an admin moves the club to 10 points."""
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        drawn_on = page_scale(bob, five_club, card=on_card)
        assert drawn_on == FIVE
        club = set_club_scale(five_club, TEN)

        if on_card:
            patch_card(client, club, "4.5", drawn_on)
        else:
            client.post(rate_url(club, novel), {"rating": "4.5", "scale": drawn_on})

        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_same_scale_still_saves(self, client, five_club, novel, alice, bob):
        """The check only stops a changed scale; a page on the current scale saves normally."""
        use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        client.post(rate_url(five_club, novel), {"rating": "4", "scale": page_scale(bob, five_club)})
        assert BookClubRating.objects.get(book=novel, rated_by_user=bob).rating_display == "great"

    def test_no_scale_sent_with_a_personal_scale_saves_nothing(self, client, five_club, novel, alice, bob):
        """A request without the scale can't be trusted for someone on a personal scale."""
        use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        client.post(rate_url(five_club, novel), {"rating": "4"})
        assert not BookClubRating.objects.filter(book=novel, rated_by_user=bob).exists()

    def test_no_scale_sent_when_following_the_club_still_saves(self, client, five_club, novel, alice, bob):
        """Pages opened before this change send no scale; for members following the club they work as before."""
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        client.post(rate_url(five_club, novel), {"rating": "4"})
        assert BookClubRating.objects.get(book=novel, rated_by_user=bob).rating_display == "4/5"

    def test_pages_send_the_scale_they_were_drawn_on(self, client, five_club, novel, alice, bob):
        """The card and the book page both carry the exact scale, including the words version."""
        version = use_words(bob, WORDS_4)
        five_club.set_current_book(book=novel, set_by_user=alice)
        client.force_login(bob)
        card = client.get(reverse("book_club_detail", kwargs={"book_club_id": five_club.id})).content.decode()
        book_page = client.get(detail_url(five_club, novel)).content.decode()
        token = f"custom:{version.pk}"
        assert f"data-signals:scale=\"'{token}'\"" in card
        assert f"data-signals:scale=\"'{token}'\"" in book_page


class TestWordVersionGuards:
    """The model itself refuses word sets that clubs couldn't read, whatever code path saves them."""

    @pytest.mark.parametrize(
        "words",
        [
            [],
            ["only"],
            [f"w{n}" for n in range(11)],
            ["ok", ""],
            ["ok", "   "],
            ["ok", "x" * 31],
            ["Good", "good"],
            "bad,good",
            ["ok", 3],
        ],
    )
    def test_invalid_words_are_never_saved(self, alice, words):
        """Invalid words are never saved."""
        with pytest.raises(ValidationError):
            CustomRatingScaleVersion.objects.create(user=alice, version=1, words=words)
        with pytest.raises(ValidationError):
            CustomRatingScaleVersion.objects.save_words(alice, words)
        assert not CustomRatingScaleVersion.objects.filter(user=alice).exists()

    def test_limits_are_inclusive(self, alice):
        """Two words, ten words and 30 characters are all allowed."""
        CustomRatingScaleVersion.objects.create(user=alice, version=1, words=["a", "b"])
        CustomRatingScaleVersion.objects.create(user=alice, version=2, words=[f"w{n}" for n in range(10)])
        CustomRatingScaleVersion.objects.create(user=alice, version=3, words=["a", "x" * 30])

    def test_rating_cannot_use_someone_elses_words(self, five_club, novel, bob, carol):
        """Bob's rating can't point at Carol's words, from the model check or the manager."""
        carols = CustomRatingScaleVersion.objects.save_words(carol, WORDS_4)[0]
        rating = BookClubRating(
            book_club=five_club,
            book=novel,
            rated_by_user=bob,
            rating=2,
            rating_scale=CUSTOM,
            custom_scale_version=carols,
        )
        with pytest.raises(ValidationError):
            rating.clean()
        with pytest.raises(ValidationError):
            BookClubRating.objects.create_or_update_rating(
                book=novel,
                book_club=five_club,
                user=bob,
                rating_value=2,
                rating_scale=CUSTOM,
                custom_scale_version=carols,
            )
        assert not BookClubRating.objects.filter(rated_by_user=bob).exists()

    @pytest.mark.parametrize("stored", [0, 5, -1, 2.5])
    def test_a_word_number_off_its_words_shows_a_question_mark(self, client, five_club, novel, alice, bob, stored):
        """A bad stored number (e.g. edited in the database) shows "?" and stays out of averages, never the top word."""
        read_book(five_club, novel, alice)
        number_rating(five_club, novel, alice, 4)
        version = use_words(bob, WORDS_4)
        rating = word_rating(five_club, novel, bob, "okay", version)
        BookClubRating.objects.filter(id=rating.id).update(rating=stored)
        rating.refresh_from_db()

        assert rating.rating_display == "?"
        assert rating.display_on_scale(FIVE) == "?"
        assert rating.normalize_rating(FIVE) is None
        client.force_login(alice)
        response = client.get(detail_url(five_club, novel))
        assert response.status_code == HTTPStatus.OK
        rows = re.findall(r'<li class="pg-list-row">(.*?)</li>', response.content.decode(), re.DOTALL)
        bobs_row = next(row for row in rows if 'href="/u/bob/' in row)
        assert ">?<" in bobs_row
        assert "okay" not in bobs_row
        assert "great" not in bobs_row
        assert response.context["average_rating"] == pytest.approx(4)


class TestDeploySafety:
    """The new user setting and the migration are safe while old and new code overlap, and to undo."""

    def test_new_user_setting_has_a_database_default(self, db):
        """Old code still serving during a deploy inserts users without the new column; the database fills in "club"."""
        assert User.rating_scale_preference.field.db_default == "club"
        migration = importlib.import_module("core.migrations.0093_personal_rating_scales").Migration
        (add_field,) = [
            op
            for op in migration.operations
            if isinstance(op, migrations.AddField) and op.name == "rating_scale_preference"
        ]
        assert add_field.field.db_default == "club"
        assert add_field.field.default == "club"


class TestMigrationUndo:
    """Undoing personal rating scales stops while any rating in words exists.

    Tests run without migrations, so these call the guard migration's undo step directly.
    """

    guard = importlib.import_module("core.migrations.0094_block_undo_with_word_ratings")

    def test_guard_is_the_undo_step(self):
        """The guard runs when the migration is undone, and does nothing going forward."""
        (operation,) = self.guard.Migration.operations
        assert operation.reverse_code is self.guard.refuse_undo_while_word_ratings_exist
        assert operation.code is migrations.RunPython.noop
        assert self.guard.Migration.dependencies == [("core", "0093_personal_rating_scales")]

    def test_undo_refused_with_word_ratings(self, five_club, novel, bob):
        """With a word rating stored, the undo raises and the rating is untouched."""
        version = use_words(bob, WORDS_4)
        word_rating(five_club, novel, bob, "good", version)
        with pytest.raises(ImproperlyConfigured, match="1 rating"):
            self.guard.refuse_undo_while_word_ratings_exist(django_apps, None)
        assert BookClubRating.objects.get(book=novel).rating_display == "good"

    def test_undo_allowed_without_word_ratings(self, five_club, novel, bob):
        """With only number ratings (and words saved but unused), the undo passes."""
        use_words(bob, WORDS_4)
        number_rating(five_club, novel, bob, 4)
        self.guard.refuse_undo_while_word_ratings_exist(django_apps, None)
