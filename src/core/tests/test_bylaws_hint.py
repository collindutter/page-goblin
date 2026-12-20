"""A hint on Overview for admins of a club with no bylaws (issue #587)."""

import pytest
from django.urls import reverse


def _overview_html(client, book_club) -> str:
    return client.get(reverse("book_club_detail", kwargs={"book_club_id": book_club.id})).content.decode()


@pytest.mark.django_db
class TestBylawsHint:
    """Only admins, who can write bylaws, see the hint, and only while there are none."""

    def test_admin_sees_hint_when_no_bylaws(self, client, user, book_club):
        """The hint links to the bylaws box in Settings."""
        client.force_login(user)
        html = _overview_html(client, book_club)
        assert 'id="club-bylaws-hint"' in html
        config_url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
        assert f'href="{config_url}#bylaws-form"' in html

    def test_member_sees_no_hint(self, client, other_user, book_club, other_membership):
        """Members can't add bylaws, so they see nothing, as before."""
        client.force_login(other_user)
        assert 'id="club-bylaws-hint"' not in _overview_html(client, book_club)

    def test_no_hint_once_bylaws_exist(self, client, user, book_club):
        """With bylaws written, admins see the bylaws instead of the hint."""
        book_club.bylaws = "No spoilers."
        book_club.save()
        client.force_login(user)
        html = _overview_html(client, book_club)
        assert 'id="club-bylaws-hint"' not in html
        assert 'id="club-bylaws"' in html
