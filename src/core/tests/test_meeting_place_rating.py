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
class TestClubPlaces:
    """Summing up the places a club's members rated, without exposing anyone's own rating."""

    def test_groups_same_place_ignoring_case_and_spaces(self, user, other_user, book_club, book, other_membership):
        """Groups same place ignoring case and spaces, under the most recent spelling."""
        newer = _past_meeting(book_club, book, user, "Public  Library", days_ago=5)
        older = _past_meeting(book_club, book, user, "public library", days_ago=40)
        MeetingPlaceRating.objects.create(meeting=newer, user=user, rating=5)
        MeetingPlaceRating.objects.create(meeting=older, user=other_user, rating=2)

        places = MeetingPlaceRating.objects.club_places(book_club, user)

        assert len(places) == 1
        assert places[0].name == "Public Library"  # most recent spelling, spaces tidied
        assert places[0].club_average == 3.5
        assert places[0].rater_count == 2
        assert places[0].your_rating == 5

    def test_your_rating_is_only_your_own(self, user, other_user, book_club, book, other_membership):
        """Your rating averages only your own ratings of the place."""
        first = _past_meeting(book_club, book, user, "Park", days_ago=5)
        second = _past_meeting(book_club, book, user, "Park", days_ago=50)
        MeetingPlaceRating.objects.create(meeting=first, user=user, rating=4)
        MeetingPlaceRating.objects.create(meeting=second, user=user, rating=3)
        MeetingPlaceRating.objects.create(meeting=first, user=other_user, rating=1)

        mine = MeetingPlaceRating.objects.club_places(book_club, user)[0]
        theirs = MeetingPlaceRating.objects.club_places(book_club, other_user)[0]

        assert mine.your_rating == 3.5
        assert theirs.your_rating == 1
        assert mine.club_average == theirs.club_average == round(8 / 3, 1)

    def test_no_club_average_with_one_rater(self, user, other_user, book_club, book, other_membership):
        """A place one member rated shows no club average, even to that member."""
        meeting = _past_meeting(book_club, book, user, "Cafe", days_ago=5)
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=2)

        places = MeetingPlaceRating.objects.club_places(book_club, user)

        assert len(places) == 1
        assert places[0].club_average is None
        assert places[0].your_rating == 2

    def test_place_one_other_member_rated_is_hidden(self, user, other_user, book_club, book, other_membership):
        """A place only one other member rated is left out, so their rating can't be read off it."""
        meeting = _past_meeting(book_club, book, user, "Cafe", days_ago=5)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=2)

        assert MeetingPlaceRating.objects.club_places(book_club, user) == []

    def test_one_member_rating_many_meetings_still_one_rater(self, user, other_user, book_club, book, other_membership):
        """One member rating a place at three meetings still counts as one rater."""
        for days_ago in (5, 30, 60):
            meeting = _past_meeting(book_club, book, user, "Cafe", days_ago=days_ago)
            MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=5)

        assert MeetingPlaceRating.objects.club_places(book_club, user) == []

    def test_sorted_by_club_average_then_name_then_places_without_one(
        self, user, other_user, book_club, book, other_membership
    ):
        """Places with a club average come first, best first then by name; the rest after."""
        for location, mine, theirs in [("Cafe B", 3, 3), ("Cafe A", 3, 3), ("Park", 5, 5), ("Alley", 1, None)]:
            meeting = _past_meeting(book_club, book, user, location, days_ago=10)
            MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=mine)
            if theirs is not None:
                MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=theirs)

        names = [place.name for place in MeetingPlaceRating.objects.club_places(book_club, user)]

        assert names == ["Park", "Cafe A", "Cafe B", "Alley"]

    def test_only_includes_this_club(self, user, other_user, book_club, book, other_membership):
        """Ratings from another club's meetings are left out."""
        other_club = book_club.__class__.objects.create_with_admin(name="Other Club", admin_user=user)
        elsewhere = _past_meeting(other_club, book, user, "Elsewhere", days_ago=5)
        MeetingPlaceRating.objects.create(meeting=elsewhere, user=user, rating=5)
        MeetingPlaceRating.objects.create(meeting=elsewhere, user=other_user, rating=5)

        assert MeetingPlaceRating.objects.club_places(book_club, user) == []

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
        assert "Where the club liked meeting" not in content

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
        assert "Where the club liked meeting" in content
        place = response.context["club_places"][0]
        assert place.club_average == 2.5
        assert place.your_rating == 4

    def test_other_members_do_not_see_your_rating(self, client, user, other_user, book_club, meeting, other_membership):
        """Other members do not see your rating when you're the only one who rated."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        client.force_login(other_user)
        response = client.get(_history_url(book_club))

        content = response.content.decode()
        assert "Rate this place" in content
        assert "Where the club liked meeting" not in content
        assert response.context["club_places"] == []

    def test_club_sees_average_not_who_gave_what(self, client, user, other_user, book_club, meeting, other_membership):
        """With two raters, each sees the club average and their own stars, never the other's."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=5)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=2)
        client.force_login(other_user)
        response = client.get(_history_url(book_club))

        content = response.content.decode()
        assert "Where the club liked meeting" in content
        assert "3.5" in content
        assert "2 members" in content
        assert "You: 2" in content
        assert "You: 5" not in content
