"""Times members read are shown in their own timezone, not labeled or seeded as UTC."""

from datetime import UTC, datetime
from http import HTTPStatus
from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse

from core.management.commands.seed_data import SEED_MEETING_HOUR, SEED_TIMEZONE, _evening_in_seed_timezone
from core.models import BookClubConfiguration


@pytest.mark.django_db
def test_select_suggesters_shows_close_time_in_viewer_timezone(client, user, book_club, poll):
    """The poll close time reads as the viewer's local time, with no UTC label."""
    config = book_club.get_configuration()
    config.poll_suggestor_type = BookClubConfiguration.PollSuggesterType.PICK_X
    config.poll_suggestor_x = 1
    config.save()
    poll.poll_closes_at = datetime(2027, 1, 8, 3, 0, tzinfo=UTC)  # 7:00 PM on Jan 7 in Los Angeles
    poll.save(update_fields=["poll_closes_at"])

    client.force_login(user)
    client.cookies["django_timezone"] = "America/Los_Angeles"
    url = reverse("poll_select_suggesters", kwargs={"book_club_id": book_club.id, "poll_id": poll.id})
    response = client.get(url)

    assert response.status_code == HTTPStatus.OK
    content = response.content.decode()
    assert "Jan 07, 2027 7:00 PM" in content
    assert " UTC" not in content


def test_seed_meetings_land_in_the_evening_in_the_seed_timezone():
    """Seeded meeting times are an evening hour where members are, not a leftover UTC hour."""
    early_morning_utc = datetime(2026, 12, 20, 9, 45, tzinfo=UTC)  # 1:45 AM in Los Angeles

    evening = _evening_in_seed_timezone(early_morning_utc)

    assert evening.tzinfo == SEED_TIMEZONE
    assert (evening.hour, evening.minute) == (SEED_MEETING_HOUR, 0)
    assert evening.date() == early_morning_utc.astimezone(ZoneInfo("America/Los_Angeles")).date()
