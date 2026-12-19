"""Tests for rating where a past meeting was held (issue #51)."""

from datetime import timedelta
from http import HTTPStatus

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, Meeting, MeetingPlaceRating, User


def _rate_url(book_club: BookClub, meeting: Meeting) -> str:
    return reverse("meeting_place_rating", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})


def _history_url(book_club: BookClub) -> str:
    return reverse("meeting_list", kwargs={"book_club_id": book_club.id})


def _past_meeting(book_club: BookClub, book: Book, user: User, location: str, days_ago: int) -> Meeting:
    return Meeting.objects.create(
        book_club=book_club,
        book=book,
        in_charge_user=user,
        meeting_at=timezone.now() - timedelta(days=days_ago),
        meeting_location=location,
    )


@pytest.mark.django_db
class TestRatePlaceView:
    """Posting a 1-5 star rating for a past meeting's location."""

    def test_member_rates_past_meeting(self, client, user, book_club, meeting):
        """Member rates past meeting."""
        client.force_login(user)
        response = client.post(_rate_url(book_club, meeting), {"rating": "4"})

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{_history_url(book_club)}#meeting-{meeting.id}"
        rating = MeetingPlaceRating.objects.get(meeting=meeting, user=user)
        assert rating.rating == 4

    def test_posting_again_changes_rating(self, client, user, book_club, meeting):
        """Posting again changes rating."""
        client.force_login(user)
        client.post(_rate_url(book_club, meeting), {"rating": "2"})
        client.post(_rate_url(book_club, meeting), {"rating": "5"})

        ratings = MeetingPlaceRating.objects.filter(meeting=meeting, user=user)
        assert ratings.count() == 1
        assert ratings.get().rating == 5

    @pytest.mark.parametrize("value", ["0", "6", "3.5", "", "abc"])
    def test_rejects_values_outside_one_to_five(self, client, user, book_club, meeting, value):
        """Rejects values outside one to five."""
        client.force_login(user)
        response = client.post(_rate_url(book_club, meeting), {"rating": value})

        assert response.status_code == HTTPStatus.FOUND
        assert not MeetingPlaceRating.objects.exists()

    def test_cannot_rate_upcoming_meeting(self, client, user, book_club, upcoming_meeting):
        """Cannot rate upcoming meeting."""
        client.force_login(user)
        client.post(_rate_url(book_club, upcoming_meeting), {"rating": "4"})

        assert not MeetingPlaceRating.objects.exists()

    def test_cannot_rate_meeting_without_location(self, client, user, book_club, book):
        """Cannot rate meeting without location."""
        no_place = _past_meeting(book_club, book, user, "   ", days_ago=3)
        client.force_login(user)
        client.post(_rate_url(book_club, no_place), {"rating": "4"})

        assert not MeetingPlaceRating.objects.exists()

    def test_non_member_gets_404(self, client, other_user, book_club, meeting):
        """Non member gets 404."""
        client.force_login(other_user)
        response = client.post(_rate_url(book_club, meeting), {"rating": "4"})

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert not MeetingPlaceRating.objects.exists()

    def test_unauthenticated_redirects_to_login(self, client, book_club, meeting):
        """Unauthenticated redirects to login."""
        response = client.post(_rate_url(book_club, meeting), {"rating": "4"})

        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url
        assert not MeetingPlaceRating.objects.exists()

    def test_get_not_allowed(self, client, user, book_club, meeting):
        """Get not allowed."""
        client.force_login(user)
        response = client.get(_rate_url(book_club, meeting))

        assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


@pytest.mark.django_db
class TestPlacesForUser:
    """Summing up a member's rated places in a club."""

    def test_groups_same_place_ignoring_case_and_spaces(self, user, book_club, book):
        """Groups same place ignoring case and spaces."""
        newer = _past_meeting(book_club, book, user, "Public  Library", days_ago=5)
        older = _past_meeting(book_club, book, user, "public library", days_ago=40)
        MeetingPlaceRating.objects.create(meeting=newer, user=user, rating=5)
        MeetingPlaceRating.objects.create(meeting=older, user=user, rating=2)

        places = MeetingPlaceRating.objects.places_for_user(user, book_club)

        assert len(places) == 1
        assert places[0].name == "Public Library"  # most recent spelling, spaces tidied
        assert places[0].average_rating == 3.5
        assert places[0].rating_count == 2

    def test_sorted_best_first_then_by_name(self, user, book_club, book):
        """Sorted best first then by name."""
        for location, stars in [("Cafe B", 3), ("Cafe A", 3), ("Park", 5)]:
            meeting = _past_meeting(book_club, book, user, location, days_ago=10)
            MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=stars)

        names = [place.name for place in MeetingPlaceRating.objects.places_for_user(user, book_club)]

        assert names == ["Park", "Cafe A", "Cafe B"]

    def test_only_includes_own_ratings_in_this_club(self, user, other_user, book_club, book, other_membership):
        """Only includes own ratings in this club."""
        mine = _past_meeting(book_club, book, user, "Mine", days_ago=5)
        theirs = _past_meeting(book_club, book, user, "Theirs", days_ago=6)
        MeetingPlaceRating.objects.create(meeting=mine, user=user, rating=4)
        MeetingPlaceRating.objects.create(meeting=theirs, user=other_user, rating=5)

        other_club = book_club.__class__.objects.create_with_admin(name="Other Club", admin_user=user)
        elsewhere = _past_meeting(other_club, book, user, "Elsewhere", days_ago=5)
        MeetingPlaceRating.objects.create(meeting=elsewhere, user=user, rating=5)

        names = [place.name for place in MeetingPlaceRating.objects.places_for_user(user, book_club)]

        assert names == ["Mine"]

    def test_rating_must_be_between_one_and_five(self, user, meeting):
        """Rating must be between one and five."""
        with pytest.raises(IntegrityError), transaction.atomic():
            MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=6)

    def test_one_rating_per_member_per_meeting(self, user, meeting):
        """One rating per member per meeting."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=3)
        with pytest.raises(IntegrityError), transaction.atomic():
            MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)


@pytest.mark.django_db
class TestMeetingHistoryPage:
    """The Meeting History page shows the stars and the rated places."""

    def test_shows_rating_form_for_past_meeting_with_place(self, client, user, book_club, meeting):
        """Shows rating form for past meeting with place."""
        client.force_login(user)
        response = client.get(_history_url(book_club))

        content = response.content.decode()
        assert _rate_url(book_club, meeting) in content
        assert "Rate this place" in content
        assert "Places you've rated" not in content

    def test_no_rating_form_for_meeting_without_place(self, client, user, book_club, book):
        """No rating form for meeting without place."""
        no_place = _past_meeting(book_club, book, user, "", days_ago=3)
        client.force_login(user)
        response = client.get(_history_url(book_club))

        assert _rate_url(book_club, no_place) not in response.content.decode()

    def test_shows_your_rating_and_rated_places(self, client, user, other_user, book_club, meeting, other_membership):
        """Shows your rating and rated places."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=1)
        client.force_login(user)
        response = client.get(_history_url(book_club))

        content = response.content.decode()
        assert "Your rating of this place" in content
        assert "checked" in content.split('aria-label="4 stars"')[1].split(">")[0]
        assert "checked" not in content.split('aria-label="5 stars"')[1].split(">")[0]
        assert "Places you've rated" in content
        assert response.context["rated_places"][0].average_rating == 4

    def test_other_members_do_not_see_your_rating(self, client, user, other_user, book_club, meeting, other_membership):
        """Other members do not see your rating."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        client.force_login(other_user)
        response = client.get(_history_url(book_club))

        content = response.content.decode()
        assert "Rate this place" in content
        assert "Places you've rated" not in content
        assert response.context["rated_places"] == []
