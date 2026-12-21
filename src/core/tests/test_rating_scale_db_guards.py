"""Rating scale data stays readable even when code writes it in bulk, skipping the model's checks."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction

from core.models import Book, BookClub, BookClubRating, CustomRatingScaleVersion, User

WORDS = ["bad", "okay", "good", "great"]


def plain(model: type[models.Model]) -> models.QuerySet:
    """A queryset with none of the model's own guards, like a hand edit in the database."""
    return models.QuerySet(model)


@pytest.fixture
def member(db):
    """A member with their own words."""
    return User.objects.create_user(username="wordy", password="x")


@pytest.fixture
def other_member(db):
    """Another member with their own words."""
    return User.objects.create_user(username="other", password="x")


@pytest.fixture
def version(member):
    """The member's words."""
    return CustomRatingScaleVersion.objects.save_words(member, WORDS)[0]


@pytest.fixture
def word_rating(member, version):
    """A rating of "good" (word 3 of 4) in the member's own words."""
    club = BookClub.objects.create(name="Club")
    book = Book.objects.create(title="Book", author="Author")
    return BookClubRating.objects.create(
        book_club=club,
        book=book,
        rated_by_user=member,
        rating=3,
        rating_scale=BookClubRating.RatingScale.CUSTOM,
        custom_scale_version=version,
    )


class TestDatabaseRefusesUnreadableData:
    """Database checks hold even for writes that skip every Python check (raw manager, hand edits)."""

    @pytest.mark.parametrize("words", [["only"], [f"w{n}" for n in range(11)], []])
    def test_words_outside_the_limits(self, member, words):
        """A version always has MIN_WORDS to MAX_WORDS words."""
        with pytest.raises(IntegrityError), transaction.atomic():
            plain(CustomRatingScaleVersion).bulk_create([CustomRatingScaleVersion(user=member, version=1, words=words)])

    def test_word_limits_match_the_database_check(self):
        """The model's word limits and the database check agree."""
        assert (CustomRatingScaleVersion.MIN_WORDS, CustomRatingScaleVersion.MAX_WORDS) == (2, 10)

    @pytest.mark.parametrize("value", [0, -1, 2.5, 11])
    def test_word_rating_that_is_not_a_word_number(self, word_rating, value):
        """A rating in words is a whole number from 1 to 10."""
        with pytest.raises(IntegrityError), transaction.atomic():
            plain(BookClubRating).filter(pk=word_rating.pk).update(rating=value)

    def test_number_scales_are_not_limited_to_word_numbers(self, word_rating):
        """The word-number check leaves 5-star and 10-point ratings alone."""
        plain(BookClubRating).filter(pk=word_rating.pk).update(
            rating=0, rating_scale=BookClubRating.RatingScale.TEN_POINT, custom_scale_version=None
        )


class TestBulkWritesKeepTheModelChecks:
    """update(), bulk_update() and bulk_create() can't change what clean() checks together."""

    def test_update_cant_point_a_rating_at_someone_elses_words(self, word_rating, other_member):
        """The database can't see whose words a rating uses, so update() refuses that field."""
        theirs = CustomRatingScaleVersion.objects.save_words(other_member, ["no", "yes"])[0]
        with pytest.raises(ValueError, match="custom_scale_version"):
            BookClubRating.objects.filter(pk=word_rating.pk).update(custom_scale_version=theirs)
        word_rating.refresh_from_db()
        assert word_rating.custom_scale_version.user == word_rating.rated_by_user

    def test_update_cant_move_a_rating_to_another_member(self, word_rating, other_member):
        """Changing whose rating it is would leave it on someone else's words."""
        with pytest.raises(ValueError, match="rated_by_user"):
            word_rating.book_club.ratings.filter(pk=word_rating.pk).update(rated_by_user=other_member)

    def test_update_cant_change_the_scale(self, word_rating):
        """Switching scale in bulk would leave word numbers read as stars."""
        with pytest.raises(ValueError, match="rating_scale"):
            BookClubRating.objects.filter(pk=word_rating.pk).update(rating_scale=BookClubRating.RatingScale.FIVE_STAR)

    def test_bulk_update_refuses_guarded_fields(self, word_rating, other_member):
        """bulk_update() refuses the same fields."""
        word_rating.rated_by_user = other_member
        with pytest.raises(ValueError, match="rated_by_user"):
            BookClubRating.objects.bulk_update([word_rating], ["rated_by_user"])

    def test_bulk_create_runs_the_model_checks(self, word_rating, other_member, version):
        """bulk_create() can't create a rating on someone else's words."""
        stray = BookClubRating(
            book_club=word_rating.book_club,
            book=Book.objects.create(title="Other", author="Author"),
            rated_by_user=other_member,
            rating=2,
            rating_scale=BookClubRating.RatingScale.CUSTOM,
            custom_scale_version=version,
        )
        with pytest.raises(ValidationError, match="rater's own words"):
            BookClubRating.objects.bulk_create([stray])
        assert not BookClubRating.objects.filter(rated_by_user=other_member).exists()

    def test_versions_are_never_edited_in_bulk(self, version):
        """Versions never change, so bulk writes can't change their words or owner."""
        with pytest.raises(ValueError, match="words"):
            CustomRatingScaleVersion.objects.filter(pk=version.pk).update(words=["a", "b"])

    def test_other_fields_still_update_in_bulk(self, word_rating):
        """Fields the model doesn't check together still update in bulk."""
        assert BookClubRating.objects.filter(pk=word_rating.pk).update(reading_progress=50) == 1
