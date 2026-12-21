"""On a phone the closed poll results table fits: the suggester moves under the title (issue #698)."""

import pytest
from django.urls import reverse

from core.models import BookClubPoll, BookClubPollOption


@pytest.mark.django_db
def test_results_table_fits_a_phone(client, user, other_user, other_membership, book_club, poll, book):
    """The table drops its wide minimum on phones and shows the suggester under the title."""
    BookClubPollOption.objects.create(poll=poll, book=book, option_index=1, added_by_user=other_user)
    BookClubPoll.objects.filter(pk=poll.pk).update(status=BookClubPoll.Status.CLOSED)
    client.force_login(user)

    content = client.get(reverse("poll_detail", args=[book_club.id, poll.id])).content.decode()
    table = content[content.index("All Results") :]
    table = table[: table.index("</table>")]

    assert "pg-table pg-table-zebra max-sm:min-w-0" in table
    assert '<th class="text-center max-sm:hidden">Suggested By</th>' in table
    under_title = table[table.index('text-sm text-muted sm:hidden">') :]
    assert "Suggested by" in under_title[: under_title.index("</div>")]
    assert other_user.username in under_title[: under_title.index("</div>")]
