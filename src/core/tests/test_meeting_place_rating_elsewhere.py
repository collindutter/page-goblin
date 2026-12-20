"""Place ratings on the meeting's own page, in the MCP meeting reader and in Django admin."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import Book, BookClub, Meeting, MeetingPlaceRating, User

pytestmark = pytest.mark.django_db


def _detail_url(book_club: BookClub, meeting: Meeting) -> str:
    return reverse("meeting_detail", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})


def _rate_url(book_club: BookClub, meeting: Meeting) -> str:
    return reverse("meeting_place_rating", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})


def _past_meeting(book_club: BookClub, book: Book, user: User, location: str, days_ago: int) -> Meeting:
    return Meeting.objects.create(
        book_club=book_club,
        book=book,
        in_charge_user=user,
        meeting_at=timezone.now() - timedelta(days=days_ago),
        meeting_location=location,
    )


@pytest.fixture(autouse=True)
def no_notifications(monkeypatch):
    """Keep notification delivery out of these tests."""
    monkeypatch.setattr("core.meeting_management.notify_book_club", Mock())


class TestSummariesForMeetings:
    """The per-meeting summary behind the meeting page and MCP."""

    def test_own_rating_is_per_meeting_and_average_is_per_place(
        self, user, other_user, book_club, book, other_membership
    ):
        """Your rating is this meeting's; the club average covers every meeting at the place."""
        first = _past_meeting(book_club, book, user, "Park", days_ago=5)
        second = _past_meeting(book_club, book, user, "park ", days_ago=50)
        MeetingPlaceRating.objects.create(meeting=first, user=user, rating=5)
        MeetingPlaceRating.objects.create(meeting=second, user=user, rating=1)
        MeetingPlaceRating.objects.create(meeting=second, user=other_user, rating=3)

        summaries = MeetingPlaceRating.objects.summaries_for_meetings(book_club, user, [first, second])

        assert summaries[first.pk].your_rating == 5
        assert summaries[second.pk].your_rating == 1
        assert summaries[first.pk].club_average == summaries[second.pk].club_average == 3
        assert summaries[first.pk].club_rater_count == 2

    def test_no_club_figures_with_one_rater(self, user, other_user, book_club, book, other_membership):
        """With one rater, neither the average nor the count is shared."""
        meeting = _past_meeting(book_club, book, user, "Cafe", days_ago=5)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=2)

        summary = MeetingPlaceRating.objects.summaries_for_meetings(book_club, user, [meeting])[meeting.pk]

        assert summary.your_rating is None
        assert summary.club_average is None
        assert summary.club_rater_count is None

    def test_leaves_out_meetings_that_cant_be_rated(self, user, book_club, book, upcoming_meeting):
        """Upcoming meetings and ones without a place get no summary."""
        no_place = _past_meeting(book_club, book, user, "  ", days_ago=5)

        summaries = MeetingPlaceRating.objects.summaries_for_meetings(book_club, user, [upcoming_meeting, no_place])

        assert summaries == {}


class TestMeetingPage:
    """The meeting's own page shows the club average and your rating for a past meeting."""

    def test_shows_club_average_and_your_rating(self, client, user, other_user, book_club, meeting, other_membership):
        """Shows the club average, member count and your own stars."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=1)
        client.force_login(user)

        response = client.get(_detail_url(book_club, meeting))

        content = response.content.decode()
        assert "How was the place?" in content
        assert "2.5" in content
        assert "2 members" in content
        assert "Change rating" in content
        assert f'action="{_rate_url(book_club, meeting)}"' in content
        assert "checked" in content.split('aria-label="4 stars"')[1].split(">")[0]
        assert "checked" not in content.split('aria-label="5 stars"')[1].split(">")[0]
        assert response.context["place_summary"].your_rating == 4

    def test_other_member_sees_average_not_your_stars(
        self, client, user, other_user, book_club, meeting, other_membership
    ):
        """Another member sees the average and their own rating only."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=1)
        client.force_login(other_user)

        response = client.get(_detail_url(book_club, meeting))

        assert response.context["place_summary"].your_rating == 1
        assert response.context["place_summary"].club_average == 2.5

    def test_not_rated_yet(self, client, user, book_club, meeting):
        """Before anyone rates, the page offers to rate the place."""
        client.force_login(user)

        content = client.get(_detail_url(book_club, meeting)).content.decode()

        assert "Not enough ratings yet" in content
        assert "Not rated yet" in content
        assert "Rate this place" in content

    def test_rating_form_closed_until_asked(self, client, user, book_club, meeting):
        """The stars sit behind the Rate this place button; ?rate=1 (Meeting History's Rate link) opens them."""
        client.force_login(user)

        closed = client.get(_detail_url(book_club, meeting)).content.decode()
        opened = client.get(f"{_detail_url(book_club, meeting)}?rate=1").content.decode()

        assert '<details class="pg-place-rate" >' in closed
        assert '<details class="pg-place-rate" open>' in opened
        assert 'aria-label="1 star"' in opened

    def test_back_link_follows_where_you_came_from(self, client, user, book_club, meeting):
        """From Meeting History the back link returns there; otherwise to the club's Meetings tab."""
        client.force_login(user)

        default = client.get(_detail_url(book_club, meeting))
        from_history = client.get(f"{_detail_url(book_club, meeting)}?from=history&rate=1")

        assert default.context["back_url"] == f"{reverse('book_club_detail', args=[book_club.id])}#meetings"
        assert from_history.context["back_url"] == reverse("meeting_list", args=[book_club.id])
        assert from_history.context["back_text"] == "Meeting History"
        assert '<input type="hidden" name="from" value="history">' in from_history.content.decode()
        assert 'name="from" value="history"' not in default.content.decode()

    def test_saving_from_history_keeps_the_way_back(self, client, user, book_club, meeting):
        """Saving a rating returns to the meeting page, still pointing back to Meeting History."""
        client.force_login(user)

        response = client.post(_rate_url(book_club, meeting), {"rating": 3, "from": "history"})

        assert response.url == f"{_detail_url(book_club, meeting)}?from=history#place-rating"
        assert MeetingPlaceRating.objects.get(meeting=meeting, user=user).rating == 3

    def test_invalid_rating_reopens_the_form(self, client, user, book_club, meeting):
        """A post without stars sends you back with the form open."""
        client.force_login(user)

        plain = client.post(_rate_url(book_club, meeting), {})
        from_history = client.post(_rate_url(book_club, meeting), {"from": "history"})

        assert plain.url == f"{_detail_url(book_club, meeting)}?rate=1#place-rating"
        assert from_history.url == f"{_detail_url(book_club, meeting)}?from=history&rate=1#place-rating"
        assert not MeetingPlaceRating.objects.exists()

    def test_hidden_for_upcoming_meeting(self, client, user, book_club, upcoming_meeting):
        """An upcoming meeting has no place rating section."""
        client.force_login(user)

        response = client.get(_detail_url(book_club, upcoming_meeting))

        assert "How was the place?" not in response.content.decode()
        assert response.context["place_summary"] is None


class TestMcpMeetingReader:
    """The MCP meeting reader includes place ratings for the acting member."""

    def test_detail_and_listing_include_place_rating(
        self, user, other_user, book_club, meeting, upcoming_meeting, other_membership
    ):
        """Past meetings carry the actor's rating and the club average; upcoming ones carry none."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=2)
        actor = SimpleNamespace(user=user, book_club=book_club)

        detail = Meeting.objects.inspect_for_agent(actor.book_club, actor.user, meeting_id=meeting.pk)
        listing = Meeting.objects.inspect_for_agent(actor.book_club, actor.user)

        expected = {"your_rating": 4, "club_average": 3.0, "club_rater_count": 2}
        assert detail["place_rating"] == expected
        by_id = {item["meeting_id"]: item for item in listing["meetings"]}
        assert by_id[str(meeting.pk)]["place_rating"] == expected
        assert by_id[str(upcoming_meeting.pk)]["place_rating"] is None

    def test_reader_never_returns_another_members_stars(self, user, other_user, book_club, meeting, other_membership):
        """With only another member's rating, nothing about it comes back."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=other_user, rating=2)

        detail = Meeting.objects.inspect_for_agent(book_club, user, meeting_id=meeting.pk)

        assert detail["place_rating"] == {"your_rating": None, "club_average": None, "club_rater_count": None}


class TestDjangoAdmin:
    """Staff can see place ratings in Django admin."""

    @pytest.fixture
    def staff_client(self, client, db):
        """A client logged in as a superuser."""
        admin_user = User.objects.create_superuser(username="staff", email="staff@example.com", password="x")
        client.force_login(admin_user)
        return client

    def test_ratings_list(self, staff_client, user, meeting):
        """The place ratings list shows each rating with its place."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)

        response = staff_client.get(reverse("admin:core_meetingplacerating_changelist"))

        assert response.status_code == 200
        assert meeting.meeting_location in response.content.decode()

    def test_ratings_on_meeting_page(self, staff_client, user, meeting):
        """A meeting's admin page lists its place ratings."""
        MeetingPlaceRating.objects.create(meeting=meeting, user=user, rating=4)

        response = staff_client.get(reverse("admin:core_meeting_change", args=[meeting.pk]))

        assert response.status_code == 200
        assert "place_ratings-0-rating" in response.content.decode()
