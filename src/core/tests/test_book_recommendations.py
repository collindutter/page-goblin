"""Tests for "if you liked this, try that" book recommendations on a club book's page."""

from http import HTTPStatus

import pytest
from actstream.models import Action
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.urls import reverse

from core.models import Book, BookClub, BookClubPollOption, BookRecommendation

User = get_user_model()


@pytest.fixture
def read_book(book_club, book, second_book, user):
    """A book the club has finished reading (it was current, then the club moved on)."""
    book_club.set_current_book(book, user)
    book_club.set_current_book(second_book, user)
    return book


@pytest.fixture
def third_user(db, book_club, user):
    """A third, non-admin member of the club."""
    third = User.objects.create_user(username="thirduser", email="third@example.com", password="testpass123")
    book_club.add_member(user=third, added_by_user=user)
    return third


def _list_url(book_club: BookClub, book: Book) -> str:
    return reverse("book_recommendations", kwargs={"book_club_id": book_club.id, "book_id": book.id})


def _item_url(recommendation: BookRecommendation) -> str:
    return reverse(
        "book_recommendation",
        kwargs={
            "book_club_id": recommendation.book_club_id,
            "book_id": recommendation.source_book_id,
            "recommendation_id": recommendation.id,
        },
    )


def _detail_url(book_club: BookClub, book: Book) -> str:
    return reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})


def _recommend(
    book_club, source_book, user, title="Piranesi", author="Susanna Clarke", reason=""
) -> BookRecommendation:
    return BookRecommendation.objects.recommend(
        book_club=book_club,
        source_book=source_book,
        user=user,
        book_data={"title": title, "author": author},
        reason=reason,
    )


class TestCanRecommendFrom:
    """Tests for BookClub.can_recommend_from()."""

    def test_finished_read_can_get_recommendations(self, book_club, read_book):
        """A book the club has finished reading can get recommendations."""
        assert book_club.can_recommend_from(read_book) is True

    def test_current_book_can_get_recommendations(self, book_club, read_book, second_book):
        """The book the club is reading now can get recommendations too."""
        assert book_club.current_book == second_book
        assert book_club.can_recommend_from(second_book) is True

    def test_poll_only_book_cannot(self, book_club, poll, user):
        """A book that was only suggested in a poll isn't a club read."""
        suggested = Book.objects.create(title="Only Suggested", author="Someone")
        BookClubPollOption.objects.create(poll=poll, book=suggested, option_index=1, added_by_user=user)
        assert book_club.can_recommend_from(suggested) is False

    def test_book_read_by_another_club_cannot(self, book_club, other_user, user):
        """Reading history is per club."""
        elsewhere = BookClub.objects.create_with_admin(name="Elsewhere", admin_user=other_user)
        other_read = Book.objects.create(title="Their Book", author="Them")
        elsewhere.set_current_book(other_read, other_user)
        assert book_club.can_recommend_from(other_read) is False


class TestRecommendManager:
    """Tests for BookRecommendation.objects.recommend() and remove()."""

    def test_creates_recommendation_and_its_own_book(self, book_club, read_book, user):
        """The recommended book gets its own Book row, with the Open Library details kept."""
        recommendation = BookRecommendation.objects.recommend(
            book_club=book_club,
            source_book=read_book,
            user=user,
            book_data={
                "title": "Piranesi",
                "author": "Susanna Clarke",
                "url": "https://openlibrary.org/works/OL20893680W",
                "open_library_key": "/works/OL20893680W",
                "cover_id": 10520611,
                "page_count": 272,
                "first_publish_year": 2020,
            },
            reason="  Same dreamy unease  ",
        )
        rec_book = recommendation.recommended_book
        assert rec_book.pk != read_book.pk
        assert (rec_book.title, rec_book.author, rec_book.first_publish_year) == ("Piranesi", "Susanna Clarke", 2020)
        assert rec_book.open_library_key == "/works/OL20893680W"
        assert rec_book.cover_id == 10520611
        assert recommendation.recommended_by_user == user
        assert recommendation.reason == "Same dreamy unease"

    def test_recommended_book_stays_out_of_the_club_library(self, book_club, read_book, user):
        """Recommending a book doesn't make it a club book."""
        recommendation = _recommend(book_club, read_book, user)
        assert recommendation.recommended_book not in book_club.get_all_books()
        assert recommendation.recommended_book not in book_club.get_shelf_books()
        assert book_club.can_recommend_from(recommendation.recommended_book) is False

    def test_remove_deletes_the_owned_book(self, book_club, read_book, user):
        """Removing a recommendation also removes the Book row it created, and leaves the club book."""
        recommendation = _recommend(book_club, read_book, user)
        rec_book_id = recommendation.recommended_book_id
        recommendation.remove()
        assert not BookRecommendation.objects.filter(pk=recommendation.pk).exists()
        assert not Book.objects.filter(pk=rec_book_id).exists()
        assert Book.objects.filter(pk=read_book.pk).exists()

    def test_newest_first(self, book_club, read_book, user, other_user, other_membership):
        """Recommendations list newest first."""
        first = _recommend(book_club, read_book, user, title="First")
        second = _recommend(book_club, read_book, other_user, title="Second")
        assert list(BookRecommendation.objects.filter(source_book=read_book)) == [second, first]

    def test_can_remove(self, book_club, read_book, user, other_user, other_membership, third_user):
        """The member who made it and club admins can remove it; other members can't."""
        recommendation = _recommend(book_club, read_book, other_user)
        assert recommendation.can_remove(other_user) is True
        assert recommendation.can_remove(user) is True  # admin
        assert recommendation.can_remove(third_user) is False


class TestAddRecommendationView:
    """Tests for POST to the recommendations endpoint."""

    def test_member_adds_recommendation_from_search(self, client, book_club, read_book, other_user, other_membership):
        """A regular member can recommend a book picked from the Open Library search."""
        client.force_login(other_user)
        response = client.post(
            _list_url(book_club, read_book),
            data={
                "title": "Piranesi",
                "author": "Susanna Clarke",
                "url": "https://openlibrary.org/works/OL20893680W",
                "open_library_key": "/works/OL20893680W",
                "cover_id": "10520611",
                "page_count": "272",
                "first_publish_year": "2020",
                "reason": "Same dreamy unease",
            },
        )
        assert response.status_code == HTTPStatus.FOUND
        assert response["Location"] == _detail_url(book_club, read_book) + "#recommendations"
        recommendation = BookRecommendation.objects.get(book_club=book_club, source_book=read_book)
        assert recommendation.recommended_by_user == other_user
        assert recommendation.recommended_book.title == "Piranesi"
        assert recommendation.recommended_book.cover_id == 10520611
        assert recommendation.reason == "Same dreamy unease"

    def test_manual_entry_without_reason(self, client, book_club, read_book, user):
        """Typing a book in by hand, with no reason, works too."""
        client.force_login(user)
        response = client.post(_list_url(book_club, read_book), data={"title": "Hand Typed", "author": "A. Person"})
        assert response.status_code == HTTPStatus.FOUND
        recommendation = BookRecommendation.objects.get(source_book=read_book)
        assert recommendation.reason == ""
        assert recommendation.recommended_book.open_library_key == ""

    def test_redirect_keeps_the_book_page_query(self, client, book_club, read_book, user):
        """Coming from the book page with ?from=books returns there, so its back link still works."""
        client.force_login(user)
        referer = "http://testserver" + _detail_url(book_club, read_book) + "?from=books"
        response = client.post(
            _list_url(book_club, read_book),
            data={"title": "Piranesi", "author": "Susanna Clarke"},
            HTTP_REFERER=referer,
        )
        assert response["Location"] == _detail_url(book_club, read_book) + "?from=books#recommendations"

    def test_redirect_ignores_other_sites(self, client, book_club, read_book, user):
        """A referer on another site is never used as the redirect target."""
        client.force_login(user)
        response = client.post(
            _list_url(book_club, read_book),
            data={"title": "Piranesi", "author": "Susanna Clarke"},
            HTTP_REFERER="https://evil.example.com" + _detail_url(book_club, read_book),
        )
        assert response["Location"] == _detail_url(book_club, read_book) + "#recommendations"

    def test_rejected_for_book_club_has_not_read(self, client, book_club, user):
        """Recommendations only hang off club reads."""
        unread = Book.objects.create(title="Unread", author="Nobody")
        client.force_login(user)
        response = client.post(_list_url(book_club, unread), data={"title": "Piranesi", "author": "Susanna Clarke"})
        assert response.status_code == HTTPStatus.FOUND
        assert not BookRecommendation.objects.exists()
        assert "hasn't read" in str(next(iter(get_messages(response.wsgi_request))))

    def test_non_member_cannot_recommend(self, client, book_club, read_book, other_user):
        """Someone outside the club can't add recommendations."""
        client.force_login(other_user)
        response = client.post(_list_url(book_club, read_book), data={"title": "Piranesi", "author": "Susanna Clarke"})
        assert response.status_code in {HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND}
        assert not BookRecommendation.objects.exists()

    def test_same_member_cannot_repeat_a_title(self, client, book_club, read_book, user):
        """A member can't recommend the same title twice for the same club book (case doesn't matter)."""
        _recommend(book_club, read_book, user, title="Piranesi")
        client.force_login(user)
        response = client.post(_list_url(book_club, read_book), data={"title": "piranesi", "author": "Susanna Clarke"})
        assert response.status_code == HTTPStatus.FOUND
        assert BookRecommendation.objects.count() == 1
        assert "already recommended" in str(next(iter(get_messages(response.wsgi_request))))

    def test_different_members_can_recommend_the_same_title(
        self, client, book_club, read_book, user, other_user, other_membership
    ):
        """Two members agreeing on a book both get credit."""
        _recommend(book_club, read_book, user, title="Piranesi")
        client.force_login(other_user)
        client.post(_list_url(book_club, read_book), data={"title": "Piranesi", "author": "Susanna Clarke"})
        assert BookRecommendation.objects.filter(recommended_book__title="Piranesi").count() == 2

    def test_cannot_recommend_the_book_itself(self, client, book_club, read_book, user):
        """Recommending the club book for itself is rejected."""
        client.force_login(user)
        client.post(_list_url(book_club, read_book), data={"title": read_book.title.upper(), "author": "X"})
        assert not BookRecommendation.objects.exists()

    def test_reason_too_long_is_rejected(self, client, book_club, read_book, user):
        """The reason is a short note, capped at the model's limit."""
        client.force_login(user)
        reason = "x" * (BookRecommendation.REASON_MAX_LENGTH + 1)
        client.post(_list_url(book_club, read_book), data={"title": "Piranesi", "author": "SC", "reason": reason})
        assert not BookRecommendation.objects.exists()

    def test_author_is_required(self, client, book_club, read_book, user):
        """Like adding any book, the author is required."""
        client.force_login(user)
        client.post(_list_url(book_club, read_book), data={"title": "Piranesi"})
        assert not BookRecommendation.objects.exists()

    def test_get_not_allowed(self, client, book_club, read_book, user):
        """The collection URL only takes POST."""
        client.force_login(user)
        assert client.get(_list_url(book_club, read_book)).status_code == HTTPStatus.METHOD_NOT_ALLOWED


class TestRemoveRecommendationView:
    """Tests for DELETE on a single recommendation."""

    def test_author_removes_own(self, client, book_club, read_book, other_user, other_membership):
        """The member who made a recommendation can remove it."""
        recommendation = _recommend(book_club, read_book, other_user)
        client.force_login(other_user)
        response = client.delete(_item_url(recommendation))
        assert response.status_code == HTTPStatus.NO_CONTENT
        assert not BookRecommendation.objects.exists()
        assert not Book.objects.filter(pk=recommendation.recommended_book_id).exists()

    def test_admin_removes_anyones(self, client, book_club, read_book, user, other_user, other_membership):
        """Club admins can remove any recommendation."""
        recommendation = _recommend(book_club, read_book, other_user)
        client.force_login(user)
        assert client.delete(_item_url(recommendation)).status_code == HTTPStatus.NO_CONTENT
        assert not BookRecommendation.objects.exists()

    def test_other_member_cannot_remove(self, client, book_club, read_book, other_user, other_membership, third_user):
        """A regular member can't remove someone else's recommendation."""
        recommendation = _recommend(book_club, read_book, other_user)
        client.force_login(third_user)
        assert client.delete(_item_url(recommendation)).status_code == HTTPStatus.FORBIDDEN
        assert BookRecommendation.objects.exists()

    def test_wrong_book_in_url_is_not_found(self, client, book_club, read_book, second_book, user):
        """The recommendation must belong to the club book in the URL."""
        recommendation = _recommend(book_club, read_book, user)
        client.force_login(user)
        url = reverse(
            "book_recommendation",
            kwargs={"book_club_id": book_club.id, "book_id": second_book.id, "recommendation_id": recommendation.id},
        )
        assert client.delete(url).status_code == HTTPStatus.NOT_FOUND
        assert BookRecommendation.objects.exists()

    def test_other_clubs_recommendation_is_not_found(self, client, book_club, user, other_user):
        """A recommendation from another club can't be reached through this club's URL."""
        elsewhere = BookClub.objects.create_with_admin(name="Elsewhere", admin_user=other_user)
        their_read = Book.objects.create(title="Their Read", author="Them")
        elsewhere.set_current_book(their_read, other_user)
        recommendation = _recommend(elsewhere, their_read, other_user)
        client.force_login(user)
        url = reverse(
            "book_recommendation",
            kwargs={"book_club_id": book_club.id, "book_id": their_read.id, "recommendation_id": recommendation.id},
        )
        assert client.delete(url).status_code in {HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND}
        assert BookRecommendation.objects.exists()


class TestBookDetailPage:
    """Tests for the recommendations section on the club book's page."""

    def test_shows_recommendation_with_who_recommended_it(
        self, client, book_club, read_book, user, other_user, other_membership
    ):
        """Each recommendation shows the book, the reason and who recommended it."""
        _recommend(book_club, read_book, other_user, title="Piranesi", reason="Same dreamy unease")
        client.force_login(user)
        content = client.get(_detail_url(book_club, read_book)).content.decode()
        assert 'id="recommendations"' in content
        assert "If you liked this, try" in content
        assert "Piranesi" in content
        assert "Same dreamy unease" in content
        assert "Recommended by" in content
        assert other_user.username in content

    def test_remove_button_only_for_author_or_admin(
        self, client, book_club, read_book, other_user, other_membership, third_user
    ):
        """Only people who can remove a recommendation see the remove button."""
        recommendation = _recommend(book_club, read_book, other_user)
        delete_url = _item_url(recommendation)
        client.force_login(third_user)
        assert delete_url not in client.get(_detail_url(book_club, read_book)).content.decode()
        client.force_login(other_user)
        assert delete_url in client.get(_detail_url(book_club, read_book)).content.decode()

    def test_empty_state_and_form(self, client, book_club, read_book, user):
        """With no recommendations yet, the page invites one and has the form."""
        client.force_login(user)
        content = client.get(_detail_url(book_club, read_book)).content.decode()
        assert "No recommendations yet" in content
        assert "Recommend a book" in content
        assert _list_url(book_club, read_book) in content

    def test_hidden_for_books_the_club_has_not_read(self, client, book_club, poll, user):
        """Poll-only books don't show the section."""
        suggested = Book.objects.create(title="Only Suggested", author="Someone")
        BookClubPollOption.objects.create(poll=poll, book=suggested, option_index=1, added_by_user=user)
        client.force_login(user)
        content = client.get(_detail_url(book_club, suggested)).content.decode()
        assert 'id="recommendations"' not in content

    def test_only_this_books_recommendations(self, client, book_club, read_book, second_book, user):
        """Recommendations for another club book don't show up here."""
        _recommend(book_club, second_book, user, title="For The Other Book")
        _recommend(book_club, read_book, user, title="For This Book")
        client.force_login(user)
        content = client.get(_detail_url(book_club, read_book)).content.decode()
        assert "For This Book" in content
        assert "For The Other Book" not in content


class TestActivityFeed:
    """Recommending a book shows up in the club's activity feed."""

    def test_recommend_adds_feed_entry(self, book_club, read_book, user):
        """The feed reads "<member> recommended <book> to readers of <club book>"."""
        recommendation = _recommend(book_club, read_book, user, title="Piranesi", author="Susanna Clarke")
        activity = Action.objects.get(verb="recommended")
        assert activity.actor == user
        assert activity.action_object == book_club
        assert activity.target == recommendation
        assert str(activity.target) == f"Piranesi by Susanna Clarke to readers of {read_book.title}"

    def test_feed_entry_shows_on_club_activity_page(
        self, client, book_club, read_book, user, other_user, other_membership
    ):
        """Other members see the recommendation in the club's activity list."""
        _recommend(book_club, read_book, user, title="Piranesi", author="Susanna Clarke")
        client.force_login(other_user)
        content = client.get(reverse("activity_list", kwargs={"book_club_id": book_club.id})).content.decode()
        assert "recommended" in content
        assert f"Piranesi by Susanna Clarke to readers of {read_book.title}" in content

    def test_feed_entry_shows_on_overview(self, client, book_club, read_book, user):
        """The club overview's recent activity includes it."""
        _recommend(book_club, read_book, user, title="Piranesi", author="Susanna Clarke")
        client.force_login(user)
        content = client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()
        assert f"Piranesi by Susanna Clarke to readers of {read_book.title}" in content

    def test_view_post_adds_feed_entry(self, client, book_club, read_book, other_user, other_membership):
        """Adding through the page records who recommended it."""
        client.force_login(other_user)
        client.post(_list_url(book_club, read_book), data={"title": "Piranesi", "author": "Susanna Clarke"})
        assert Action.objects.filter(verb="recommended", actor_object_id=str(other_user.pk)).count() == 1

    def test_failed_post_adds_no_feed_entry(self, client, book_club, read_book, user):
        """A rejected recommendation leaves the feed alone."""
        client.force_login(user)
        client.post(_list_url(book_club, read_book), data={"title": "Piranesi"})
        assert not Action.objects.filter(verb="recommended").exists()

    def test_remove_drops_feed_entry(self, book_club, read_book, user, second_book):
        """Removing a recommendation takes its feed entry with it, and leaves other activity."""
        first = _recommend(book_club, read_book, user, title="Piranesi")
        _recommend(book_club, read_book, user, title="Klara and the Sun")
        other_actions = Action.objects.exclude(verb="recommended").count()
        first.remove()
        assert list(Action.objects.filter(verb="recommended").values_list("target_object_id", flat=True)) == [
            str(BookRecommendation.objects.get().pk)
        ]
        assert Action.objects.exclude(verb="recommended").count() == other_actions
