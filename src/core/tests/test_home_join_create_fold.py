"""Home shows the Join and Create cards in full only to people with no club (issue #653)."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.tests.test_design_system import Elements

User = get_user_model()


def _home_html(client) -> str:
    return client.get(reverse("index")).content.decode()


def _fold(html: str) -> list[dict[str, str | None]]:
    return [d for d in Elements(html).select("details") if "data-join-or-start" in d]


@pytest.mark.django_db
class TestHomeJoinCreateFold:
    """Club members get one closed line; people with no club get the full cards up top."""

    def test_member_sees_one_closed_line(self, client, user, book_club):
        """In a club, Join and Create sit behind a closed "Join or start another club" line."""
        client.force_login(user)
        html = _home_html(client)
        fold = _fold(html)
        assert len(fold) == 1
        assert "open" not in fold[0]
        assert "Join or start another club" in html
        # The cards are still there inside the fold, so joining with a code still works
        assert html.index("data-join-or-start") < html.index("pg-dashboard-onboarding")
        assert f'action="{reverse("book_club_join")}"' in html

    def test_no_club_sees_full_cards_and_no_fold(self, client, db):
        """With no club, the cards show open at the top, as before."""
        loner = User.objects.create_user(username="loner", password="x", email="loner@example.com")
        client.force_login(loner)
        html = _home_html(client)
        assert _fold(html) == []
        assert "Join or start another club" not in html
        assert html.count("pg-dashboard-onboarding") == 1
        assert "Enter a 6-character code to join an existing club" in html
