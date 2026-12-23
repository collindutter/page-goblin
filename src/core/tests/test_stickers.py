"""Tests for stickers (#488): first to rate, club streaks, backfill and display."""

from datetime import timedelta
from http import HTTPStatus
from io import StringIO
from unittest import mock

import pytest
from actstream.models import Action
from django.contrib.messages import get_messages
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, BookClubCurrentBookHistory, BookClubRating, UserSticker
from core.notifications import NotificationType
from core.notifications.messages import get_message
from core.stickers import FIRST_RATING, STICKERS, streak_slug
from core.views.home import _sticker_shelf

FIVE_STAR = BookClubRating.RatingScale.FIVE_STAR


@pytest.fixture
def make_club_books(book_club, user):
    """Return a factory that adds N books to the club history, oldest first."""

    def _make(count: int) -> list[Book]:
        start = timezone.now() - timedelta(days=count * 30)
        books = []
        for index in range(count):
            book = Book.objects.create(title=f"Club Book {index + 1}", author="Author")
            entry = BookClubCurrentBookHistory.objects.create(book_club=book_club, book=book, set_by_user=user)
            # set_at is auto_now_add, so pin it to give the history a clear order.
            BookClubCurrentBookHistory.objects.filter(pk=entry.pk).update(set_at=start + timedelta(days=index * 30))
            books.append(book)
        return books

    return _make


@pytest.fixture
def no_push():
    """Stop sticker pushes from reaching webpush."""
    with mock.patch("core.models.notify_user") as notify:
        yield notify


def _rate(book_club, book, user, value=4.0, *, is_historical=False) -> BookClubRating:
    return BookClubRating.objects.create_or_update_rating(
        book=book,
        book_club=book_club,
        user=user,
        rating_value=value,
        rating_scale=FIVE_STAR,
        is_historical=is_historical,
    )[0]


def _slugs(user) -> set[str]:
    return set(UserSticker.objects.filter(user=user).values_list("sticker", flat=True))


@pytest.mark.smoke
class TestRatedAt:
    """BookClubRating.rated_at tracks when a rating value first appears."""

    def test_set_on_create(self, book_club, book, user, no_push):
        """A new rating gets rated_at."""
        rating = _rate(book_club, book, user)
        assert rating.rated_at is not None

    def test_progress_only_row_has_none_until_rated(self, book_club, book, user, no_push):
        """Progress-only rows have no rated_at; it is stamped when a rating is added."""
        progress, _, _ = BookClubRating.objects.create_or_update_progress(
            book=book, book_club=book_club, user=user, progress_value=40
        )
        assert progress.rated_at is None

        rating = _rate(book_club, book, user)
        assert rating.pk == progress.pk
        assert rating.rated_at is not None
        assert rating.rated_at >= rating.created_at

    def test_not_moved_by_rating_change(self, book_club, book, user, no_push):
        """Changing the value keeps the original rated_at."""
        rating = _rate(book_club, book, user, 3.0)
        first_rated_at = rating.rated_at
        rating = _rate(book_club, book, user, 5.0)
        assert rating.rated_at == first_rated_at


@pytest.mark.smoke
class TestFirstRatingSticker:
    """The first member to rate a club book gets the "first to rate" sticker."""

    def test_first_rater_wins(self, book_club, user, other_user, other_membership, make_club_books, no_push):
        """Only the first rater gets it."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user)
        _rate(book_club, book, other_user)

        sticker = UserSticker.objects.get(sticker=FIRST_RATING)
        assert sticker.user == user
        assert sticker.book == book
        assert sticker.book_club == book_club
        assert FIRST_RATING not in _slugs(other_user)

    def test_one_per_book(self, book_club, user, make_club_books, no_push):
        """Each club book has its own winner."""
        books = make_club_books(2)
        for book in books:
            _rate(book_club, book, user)
        assert UserSticker.objects.filter(user=user, sticker=FIRST_RATING).count() == 2

    def test_rerating_after_delete_does_not_duplicate(self, book_club, user, make_club_books, no_push):
        """Deleting and re-rating doesn't award a second sticker."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user).delete()
        _rate(book_club, book, user)
        assert UserSticker.objects.filter(sticker=FIRST_RATING).count() == 1

    def test_progress_then_rating_counts(self, book_club, user, make_club_books, no_push):
        """A progress-only row that later gets a rating still earns the sticker."""
        (book,) = make_club_books(1)
        BookClubRating.objects.create_or_update_progress(book=book, book_club=book_club, user=user, progress_value=10)
        assert FIRST_RATING not in _slugs(user)
        _rate(book_club, book, user)
        assert FIRST_RATING in _slugs(user)

    def test_earlier_rating_without_sticker_blocks_award(
        self,
        book_club,
        user,
        other_user,
        other_membership,
        make_club_books,
        no_push,
    ):
        """Someone who rated earlier (before stickers existed) still counts as first."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user)
        UserSticker.objects.all().delete()  # as if rated before launch

        _rate(book_club, book, other_user)
        assert FIRST_RATING not in _slugs(other_user)

    def test_rating_from_before_stickers_counts_as_earlier(
        self,
        book_club,
        user,
        other_user,
        other_membership,
        make_club_books,
        no_push,
    ):
        """A rated row with no rated_at (pre-launch data) beats a new rating."""
        (book,) = make_club_books(1)
        BookClubRating.objects.create(
            book_club=book_club, book=book, rated_by_user=user, rating=4.0, rating_scale=FIVE_STAR
        )
        _rate(book_club, book, other_user)
        assert not UserSticker.objects.filter(sticker=FIRST_RATING).exists()

    def test_late_rating_earns_nothing(self, book_club, user, make_club_books, no_push):
        """A late rating (added after the book closed) doesn't win first to rate."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user, is_historical=True)
        assert not UserSticker.objects.exists()


@pytest.mark.smoke
class TestStreakStickers:
    """Rating club books in a row earns streak stickers at 5, 10 and 25."""

    def test_five_in_a_row(self, book_club, user, make_club_books, no_push):
        """The fifth book in a row earns the 5-book streak."""
        books = make_club_books(5)
        for book in books[:4]:
            _rate(book_club, book, user)
        assert streak_slug(5) not in _slugs(user)

        _rate(book_club, books[4], user)
        sticker = UserSticker.objects.get(user=user, sticker=streak_slug(5))
        assert sticker.book is None
        assert sticker.book_club == book_club

    def test_gap_breaks_streak(self, book_club, user, make_club_books, no_push):
        """An unrated book in the middle breaks the run."""
        books = make_club_books(6)
        for index, book in enumerate(books):
            if index != 2:
                _rate(book_club, book, user)
        assert streak_slug(5) not in _slugs(user)

    def test_unrated_current_book_does_not_break(self, book_club, user, make_club_books, no_push):
        """The run is anchored on the rated book, so a newer unrated book doesn't matter."""
        books = make_club_books(6)  # the 6th book is current and unrated
        for book in books[:5]:
            _rate(book_club, book, user)
        assert streak_slug(5) in _slugs(user)

    def test_filling_a_gap_counts_books_after_it(self, book_club, user, make_club_books, no_push):
        """Rating a book that bridges a gap counts the rated books on both sides."""
        books = make_club_books(5)
        for index, book in enumerate(books):
            if index != 1:
                _rate(book_club, book, user)
        assert streak_slug(5) not in _slugs(user)

        _rate(book_club, books[1], user)
        assert streak_slug(5) in _slugs(user)

    def test_earned_once_per_tier_per_club(self, book_club, user, make_club_books, no_push):
        """Breaking a streak and hitting 5 again doesn't re-award it."""
        books = make_club_books(11)
        for index, book in enumerate(books):
            if index != 5:
                _rate(book_club, book, user)

        streaks = UserSticker.objects.filter(user=user, sticker=streak_slug(5))
        assert streaks.count() == 1

    def test_ten_and_twenty_five(self, book_club, user, make_club_books, no_push):
        """Longer runs earn the higher tiers too, each once."""
        books = make_club_books(25)
        for book in books:
            _rate(book_club, book, user)
        slugs = _slugs(user)
        assert {streak_slug(5), streak_slug(10), streak_slug(25)} <= slugs
        assert UserSticker.objects.filter(user=user, sticker__startswith="streak_").count() == 3

    def test_late_ratings_break_a_streak(self, book_club, user, make_club_books, no_push):
        """Late ratings count as unrated, so they can't be used to build a streak."""
        books = make_club_books(5)
        _rate(book_club, books[0], user, is_historical=True)
        for book in books[1:]:
            _rate(book_club, book, user)
        assert streak_slug(5) not in _slugs(user)

    def test_rating_from_before_stickers_counts_toward_streak(
        self,
        book_club,
        user,
        make_club_books,
        no_push,
    ):
        """Rated rows with no rated_at (pre-launch data) still count in the run."""
        books = make_club_books(5)
        for book in books[:4]:
            BookClubRating.objects.create(
                book_club=book_club, book=book, rated_by_user=user, rating=4.0, rating_scale=FIVE_STAR
            )
        _rate(book_club, books[4], user)
        assert streak_slug(5) in _slugs(user)

    def test_streaks_are_per_user(
        self,
        book_club,
        user,
        other_user,
        other_membership,
        make_club_books,
        no_push,
    ):
        """Another member's ratings don't count toward your streak."""
        books = make_club_books(5)
        for book in books[:4]:
            _rate(book_club, book, user)
        _rate(book_club, books[4], other_user)
        assert streak_slug(5) not in _slugs(user)
        assert streak_slug(5) not in _slugs(other_user)


@pytest.mark.smoke
class TestAnnouncements:
    """New stickers show in the club feed and send a push if the member wants one."""

    def test_feed_entry_and_push(self, book_club, user, make_club_books, no_push):
        """A first-to-rate award logs a feed entry naming the book and pushes once."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user)

        entry = Action.objects.get(verb="earned the First to Rate sticker for")
        assert entry.actor == user
        assert entry.target == book
        assert entry.action_object == book_club

        no_push.assert_called_once()
        assert no_push.call_args.args[1] == NotificationType.STICKER_AWARDED

    def test_no_push_when_turned_off(self, book_club, user, make_club_books, no_push):
        """The settings toggle stops sticker pushes but not the award or the feed entry."""
        user.notify_sticker_awarded = False
        user.save()
        (book,) = make_club_books(1)
        _rate(book_club, book, user)

        assert FIRST_RATING in _slugs(user)
        assert Action.objects.filter(verb__startswith="earned the").exists()
        no_push.assert_not_called()

    def test_streak_feed_entry_has_no_target(self, book_club, user, make_club_books, no_push):
        """Streak entries read as a sentence on their own."""
        for book in make_club_books(5):
            _rate(book_club, book, user)
        entry = Action.objects.get(verb="earned the 5-Book Streak sticker")
        assert entry.target is None

    def test_push_message(self, book_club, user, make_club_books, no_push):
        """The push names the sticker and book and links to the member's profile."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user)
        sticker = UserSticker.objects.get(user=user)

        message = get_message(
            NotificationType.STICKER_AWARDED, {"sticker": sticker, "book_club": book_club, "user": user}
        )
        assert book_club.name in message.title
        assert "First to Rate" in message.body
        assert book.title in message.body
        assert message.url == reverse("public_profile", args=[user.username])


@pytest.mark.smoke
class TestBackfill:
    """`manage.py award_stickers --backfill` replays existing ratings."""

    def _seed_ratings(self, book_club, books, user) -> None:
        """Create ratings the way old data looks: rated_at set, no stickers."""
        start = timezone.now() - timedelta(days=200)
        for index, book in enumerate(books):
            rating = BookClubRating.objects.create(
                book_club=book_club, book=book, rated_by_user=user, rating=4.0, rating_scale=FIVE_STAR
            )
            BookClubRating.objects.filter(pk=rating.pk).update(rated_at=start + timedelta(days=index))

    def test_backfill_awards_with_pinned_times(self, book_club, user, make_club_books, no_push):
        """Awards are pinned to the rating that earned them and aren't announced."""
        books = make_club_books(5)
        self._seed_ratings(book_club, books, user)
        assert not UserSticker.objects.exists()

        out = StringIO()
        call_command("award_stickers", "--backfill", stdout=out)

        streak = UserSticker.objects.get(user=user, sticker=streak_slug(5))
        fifth = BookClubRating.objects.get(book=books[4], rated_by_user=user)
        assert streak.awarded_at == fifth.rated_at

        firsts = UserSticker.objects.filter(user=user, sticker=FIRST_RATING)
        assert firsts.count() == 5
        first_book_rating = BookClubRating.objects.get(book=books[0], rated_by_user=user)
        assert firsts.get(book=books[0]).awarded_at == first_book_rating.rated_at

        assert "Awarded 6 sticker(s)." in out.getvalue()
        assert not Action.objects.filter(verb__startswith="earned the").exists()
        no_push.assert_not_called()

    def test_backfill_copies_created_at_into_rated_at(self, book_club, user, make_club_books, no_push):
        """Ratings from before stickers get rated_at from created_at; progress-only rows stay empty."""
        rated_book, progress_book = make_club_books(2)
        rated = BookClubRating.objects.create(
            book_club=book_club, book=rated_book, rated_by_user=user, rating=4.0, rating_scale=FIVE_STAR
        )
        progress = BookClubRating.objects.create(
            book_club=book_club, book=progress_book, rated_by_user=user, reading_progress=30
        )
        assert rated.rated_at is None

        call_command("award_stickers", "--backfill", stdout=StringIO())

        rated.refresh_from_db()
        progress.refresh_from_db()
        assert rated.rated_at == rated.created_at
        assert progress.rated_at is None
        assert UserSticker.objects.get(sticker=FIRST_RATING).awarded_at == rated.created_at

    def test_backfill_is_idempotent(self, book_club, user, make_club_books, no_push):
        """Running it twice awards nothing new."""
        self._seed_ratings(book_club, make_club_books(5), user)
        call_command("award_stickers", "--backfill", stdout=StringIO())
        count = UserSticker.objects.count()

        out = StringIO()
        call_command("award_stickers", "--backfill", stdout=out)
        assert UserSticker.objects.count() == count
        assert "Awarded 0 sticker(s)." in out.getvalue()

    def test_backfill_first_rating_goes_to_earliest(
        self,
        book_club,
        user,
        other_user,
        other_membership,
        make_club_books,
        no_push,
    ):
        """Replay order decides the first rater, not row order."""
        (book,) = make_club_books(1)
        now = timezone.now()
        late = BookClubRating.objects.create(
            book_club=book_club, book=book, rated_by_user=user, rating=3.0, rating_scale=FIVE_STAR
        )
        early = BookClubRating.objects.create(
            book_club=book_club, book=book, rated_by_user=other_user, rating=5.0, rating_scale=FIVE_STAR
        )
        BookClubRating.objects.filter(pk=late.pk).update(rated_at=now - timedelta(days=1))
        BookClubRating.objects.filter(pk=early.pk).update(rated_at=now - timedelta(days=2))

        call_command("award_stickers", "--backfill", stdout=StringIO())
        assert UserSticker.objects.get(sticker=FIRST_RATING).user == other_user

    def test_seed_awards_stickers(self, db):
        """`mise run seed` leaves members with stickers, as the backfill does on prod."""
        call_command("seed_data", "--no-superuser", stdout=StringIO())

        assert UserSticker.objects.filter(sticker=FIRST_RATING).exists()
        assert not BookClubRating.objects.filter(rating__isnull=False, rated_at__isnull=True).exists()

    def test_requires_flag(self, db):
        """Without --backfill the command does nothing."""
        with pytest.raises(CommandError):
            call_command("award_stickers", stdout=StringIO())


@pytest.mark.smoke
class TestStickerShelf:
    """The public profile shows a sticker shelf."""

    def _award_first(self, book_club, user, make_club_books) -> Book:
        (book,) = make_club_books(1)
        _rate(book_club, book, user)
        return book

    def test_owner_sees_details(self, client, book_club, user, make_club_books, no_push):
        """The owner sees each sticker with its book and club."""
        book = self._award_first(book_club, user, make_club_books)
        client.force_login(user)
        response = client.get(reverse("public_profile", args=[user.username]))

        assert response.status_code == HTTPStatus.OK
        content = response.content.decode()
        assert STICKERS[FIRST_RATING].name in content
        assert book.title in content
        assert book_club.name in content

    def test_club_member_sees_details(
        self,
        client,
        book_club,
        user,
        other_user,
        other_membership,
        make_club_books,
        no_push,
    ):
        """A fellow member sees the book and club."""
        book = self._award_first(book_club, user, make_club_books)
        client.force_login(other_user)
        content = client.get(reverse("public_profile", args=[user.username])).content.decode()
        assert book.title in content
        assert book_club.name in content

    def test_outsider_sees_sticker_only(self, client, book_club, user, make_club_books, no_push):
        """Signed-out visitors see the sticker but not which club or book it was for."""
        book = self._award_first(book_club, user, make_club_books)
        content = client.get(reverse("public_profile", args=[user.username])).content.decode()
        assert STICKERS[FIRST_RATING].name in content
        assert book.title not in content
        assert book_club.name not in content

    def test_empty_shelf(self, client, user):
        """A member with no stickers sees a hint on their own profile."""
        client.force_login(user)
        content = client.get(reverse("public_profile", args=[user.username])).content.decode()
        assert "No stickers yet" in content

    def test_repeats_share_one_tile_with_a_count(self, client, book_club, user, make_club_books, no_push):
        """Three First to Rate stickers show as one tile marked x3, with when the latest was earned."""
        for book in make_club_books(3):
            _rate(book_club, book, user)
        client.force_login(user)
        content = client.get(reverse("public_profile", args=[user.username])).content.decode()

        assert content.count(f">{STICKERS[FIRST_RATING].name}<") == 1
        assert "\u00d73</span>" in content
        assert "earned 3 times" in content
        assert "Latest " in content
        assert "Club Book 1" not in content  # one tile can't name three books
        assert book_club.name in content  # all three are from this club

    def test_shelf_groups_newest_kind_first(self, book_club, user, make_club_books, no_push):
        """Each kind of sticker is one entry, newest kind first, counting every award."""
        books = make_club_books(5)
        for book in books:
            _rate(book_club, book, user)
        UserSticker.objects.filter(sticker=streak_slug(5)).update(awarded_at=timezone.now() + timedelta(days=1))

        shelf = _sticker_shelf(user, None)

        assert [(item["definition"].slug, item["count"]) for item in shelf] == [(streak_slug(5), 1), (FIRST_RATING, 5)]

    def test_grouped_tile_names_no_club_across_clubs(self, book_club, user, other_user, make_club_books, no_push):
        """A kind earned in two clubs names neither club on its one tile."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user)
        second_club = BookClub.objects.create_with_admin(name="Second club", admin_user=user)
        BookClubCurrentBookHistory.objects.create(book_club=second_club, book=book, set_by_user=user)
        _rate(second_club, book, user)

        (tile,) = _sticker_shelf(user, None)

        assert tile["count"] == 2
        assert tile["book_club_name"] is None
        assert tile["book_title"] is None

    def test_grouped_tile_hides_club_from_outsiders(self, book_club, user, make_club_books, no_push):
        """Grouping doesn't reveal a club to someone who can't see it."""
        for book in make_club_books(2):
            _rate(book_club, book, user)

        (tile,) = _sticker_shelf(user, set())

        assert (tile["count"], tile["book_club_name"]) == (2, None)


class TestEarnToast:
    """Members are told on the page when a rating earns them a sticker."""

    def test_rating_that_earns_a_sticker_says_so(self, client, book_club, user, membership, no_push):
        """Being first to rate the current book shows a toast for the sticker."""
        book = Book.objects.create(title="Fresh Book", author="Author")
        book_club.set_current_book(book, user)
        client.force_login(user)

        response = client.post(
            reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": book.id}),
            {"rating": "4", "scale": "five_star"},
        )

        messages = [str(message) for message in get_messages(response.wsgi_request)]
        assert f"You earned the {STICKERS[FIRST_RATING].name} sticker!" in messages

    def test_rating_that_earns_nothing_says_nothing_about_stickers(
        self, client, book_club, user, other_user, other_membership, no_push
    ):
        """The second rater gets no sticker toast."""
        book = Book.objects.create(title="Fresh Book", author="Author")
        book_club.set_current_book(book, user)
        _rate(book_club, book, user)
        client.force_login(other_user)

        response = client.post(
            reverse("rate_book", kwargs={"book_club_id": book_club.id, "book_id": book.id}),
            {"rating": "4", "scale": "five_star"},
        )

        messages = [str(message) for message in get_messages(response.wsgi_request)]
        assert not any("sticker" in message for message in messages)
        assert any("Rated" in message for message in messages)


class TestStickerAdmin:
    """Stickers have a Django admin page."""

    def test_list_and_change_pages_load(self, client, admin_user, book_club, user, make_club_books, no_push):
        """The admin list shows stickers, and a sticker opens with its dedupe key read only."""
        (book,) = make_club_books(1)
        _rate(book_club, book, user)
        sticker = UserSticker.objects.get()
        client.force_login(admin_user)

        listing = client.get(reverse("admin:core_usersticker_changelist"))
        change = client.get(reverse("admin:core_usersticker_change", args=[sticker.pk]))

        assert listing.status_code == HTTPStatus.OK
        assert user.username in listing.content.decode()
        assert change.status_code == HTTPStatus.OK
        assert 'name="dedupe_key"' not in change.content.decode()


@pytest.mark.smoke
class TestNotificationPreferences:
    """The notification settings page has a toggle for sticker pushes."""

    def test_shows_toggle(self, client, user):
        """GET shows the toggle, on by default."""
        client.force_login(user)
        response = client.get(reverse("account_notifications"))
        assert response.status_code == HTTPStatus.OK
        assert 'name="notify_sticker_awarded"' in response.content.decode()
        assert user.notify_sticker_awarded is True

    def test_turn_off(self, client, user):
        """Posting without the checkbox turns sticker pushes off."""
        client.force_login(user)
        response = client.post(reverse("account_notifications"), {})
        assert response.status_code == HTTPStatus.FOUND
        user.refresh_from_db()
        assert user.notify_sticker_awarded is False

    def test_turn_on(self, client, user):
        """Posting with the checkbox turns them back on."""
        user.notify_sticker_awarded = False
        user.save()
        client.force_login(user)
        client.post(reverse("account_notifications"), {"notify_sticker_awarded": "on"})
        user.refresh_from_db()
        assert user.notify_sticker_awarded is True
