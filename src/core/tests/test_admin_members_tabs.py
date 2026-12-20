"""The Admin tab has no duplicate Settings button, and the member list comes first on the Members tab."""

from http import HTTPStatus

import pytest
from django.urls import reverse


def _club_html(client, viewer, book_club) -> str:
    client.force_login(viewer)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    return response.content.decode()


@pytest.mark.django_db
def test_settings_link_appears_once_for_admins(client, user, book_club, other_membership):
    """The header Settings link is the only link to club settings on the club page."""
    html = _club_html(client, user, book_club)
    config_url = reverse("book_club_config", args=[book_club.id])
    assert html.count(f'href="{config_url}"') == 1
    assert "Club Settings</a>" not in html


@pytest.mark.django_db
def test_member_list_comes_before_invite_tools_for_admins(client, user, book_club, other_membership):
    """Admins see the members first, then the join code and Add Member form."""
    html = _club_html(client, user, book_club)
    members = html.index("Members (")
    assert members < html.index("Book Club Join Code")
    assert members < html.index('<h2 class="heading-subsection">Add Member</h2>')


@pytest.mark.django_db
def test_members_see_no_invite_tools(client, other_user, book_club, other_membership):
    """Plain members still see only the list."""
    html = _club_html(client, other_user, book_club)
    assert "Members (" in html
    assert "Book Club Join Code" not in html
    assert '<h2 class="heading-subsection">Add Member</h2>' not in html
