"""A suggestion's note doesn't push its Edit button under it (issue #641)."""

import pytest
from django.urls import reverse

from core.models import BookClubPollOption


@pytest.mark.django_db
def test_row_with_a_note_keeps_its_buttons_beside_the_title(client, user, book_club, book_club_config, poll, book):
    """A long note no longer pushes Edit onto its own line, and the buttons sit level with the title."""
    book_club_config.allow_suggestion_notes = True
    book_club_config.save()
    BookClubPollOption.objects.create(
        poll=poll, book=book, option_index=1, added_by_user=user, note="A long reason " * 10
    )
    client.force_login(user)

    content = client.get(reverse("poll_manage", args=[book_club.id, poll.id])).content.decode()

    assert '<div class="pg-list-col-grow basis-0">' in content
    assert '<div class="flex shrink-0 gap-2 self-start">' in content
