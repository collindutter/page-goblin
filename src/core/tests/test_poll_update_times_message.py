"""The Update Book Poll Times confirmation shows the app's readable dates."""

import pytest
from django.urls import reverse
from django.utils import timezone


@pytest.mark.django_db
def test_confirmation_uses_readable_dates(client, user, book_club, poll):
    """Saving new times confirms them like "Jan 6, 2027 1:45 AM", not "2027-01-06 01:45"."""
    year = timezone.localtime().year + 1
    client.force_login(user)

    response = client.post(
        reverse("poll_update_closing_time", args=[book_club.id, poll.id]),
        {"poll_opens_at": f"{year}-01-06T01:45", "poll_closes_at": f"{year}-02-15T13:05"},
    )

    content = response.content.decode()
    assert f"Opens Jan 6, {year} 1:45 AM, Closes Feb 15, {year} 1:05 PM" in content
    assert f"{year}-01-06 01:45" not in content
