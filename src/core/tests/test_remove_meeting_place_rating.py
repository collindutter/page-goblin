"""Tests for removing your rating of a meeting's place."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import BookClub, Meeting, MeetingPlaceRating


def _rate_url(book_club: BookClub, meeting: Meeting) -> str:
    return reverse("meeting_place_rating", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})


def _detail_url(book_club: BookClub, meeting: Meeting) -> str:
    return reverse("meeting_detail", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})


@pytest.mark.django_db
class TestRemovePlaceRating:
    """DELETE on the place rating removes only the member's own rating."""

    def test_removes_own_rating(self, client, user, book_club, meeting):
        """Removes own rating and returns to the meeting on Meeting History."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        client.force_login(user)

        response = client.delete(_rate_url(book_club, meeting))

        assert response.status_code == HTTPStatus.FOUND
        assert response.url == f"{_detail_url(book_club, meeting)}#place-rating"
        assert not MeetingPlaceRating.objects.filter(meeting=meeting, user=user).exists()

    def test_leaves_other_members_ratings(self, client, user, other_user, book_club, meeting, other_membership):
        """Leaves other members' ratings of the same meeting alone."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=2)
        client.force_login(user)

        client.delete(_rate_url(book_club, meeting))

        assert list(MeetingPlaceRating.objects.values_list("user_id", "rating")) == [(other_user.id, 2)]

    def test_removing_when_not_rated_changes_nothing(
        self, client, user, other_user, book_club, meeting, other_membership
    ):
        """Removing when you haven't rated leaves everything as it was."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=2)
        client.force_login(user)

        response = client.delete(_rate_url(book_club, meeting))

        assert response.status_code == HTTPStatus.FOUND
        assert MeetingPlaceRating.objects.count() == 1

    def test_can_rate_again_after_removing(self, client, user, book_club, meeting):
        """Can rate the place again after removing the rating."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        client.force_login(user)

        client.delete(_rate_url(book_club, meeting))
        client.post(_rate_url(book_club, meeting), {"rating": "2"})

        assert MeetingPlaceRating.objects.get(meeting=meeting, user=user).rating == 2

    def test_non_member_gets_404(self, client, user, other_user, book_club, meeting):
        """Non member gets 404 and nothing is removed."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        client.force_login(other_user)

        response = client.delete(_rate_url(book_club, meeting))

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert MeetingPlaceRating.objects.count() == 1

    def test_unauthenticated_redirects_to_login(self, client, user, book_club, meeting):
        """Unauthenticated request removes nothing."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)

        response = client.delete(_rate_url(book_club, meeting))

        assert response.status_code == HTTPStatus.FOUND
        assert "/accounts/login/" in response.url
        assert MeetingPlaceRating.objects.count() == 1

    def test_rating_in_another_club_is_404(self, client, user, book_club, meeting):
        """A meeting from another club can't be reached through this club's URL."""
        other_book_club = BookClub.objects.create_with_admin(name="Another Club", admin_user=user)
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        client.force_login(user)

        url = reverse("meeting_place_rating", kwargs={"book_club_id": other_book_club.id, "meeting_id": meeting.id})
        response = client.delete(url)

        assert response.status_code == HTTPStatus.NOT_FOUND
        assert MeetingPlaceRating.objects.count() == 1


@pytest.mark.django_db
class TestRemoveButton:
    """The meeting page offers Remove rating only once you've rated."""

    def test_shows_remove_button_when_rated(self, client, user, book_club, meeting):
        """Shows Remove rating once you've rated the place."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        client.force_login(user)

        content = client.get(_detail_url(book_club, meeting)).content.decode()

        assert "Remove rating" in content
        assert f"@delete('{_rate_url(book_club, meeting)}'" in content

    def test_no_remove_button_when_not_rated(self, client, user, other_user, book_club, meeting, other_membership):
        """No Remove rating when only someone else rated the place."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=4)
        client.force_login(user)

        content = client.get(_detail_url(book_club, meeting)).content.decode()

        assert "Remove rating" not in content
