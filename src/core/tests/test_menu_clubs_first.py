"""The menu leads with clubs, Reorder says what it does, and account pages share one short row."""

import re
from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import BookClub


def _main_navigation(html: str) -> str:
    start = html.index('aria-label="Main navigation"')
    return html[start : html.index("</nav>", start)]


@pytest.mark.django_db
def test_menu_lists_clubs_before_dashboard_and_extras_last(client, user, book_club):
    """Clubs come first, then Dashboard and My Ratings, then Activity and Pet Goblin."""
    client.force_login(user)
    nav = _main_navigation(client.get(reverse("index")).content.decode())
    order = [
        nav.index(reverse("book_club_detail", args=[book_club.id])),
        nav.index(f'href="{reverse("index")}"'),
        nav.index(reverse("user_ratings")),
        nav.index(reverse("global_activity_list")),
        nav.index(reverse("pet_goblin")),
    ]
    assert order == sorted(order)


@pytest.mark.django_db
def test_reorder_controls_use_up_down_arrows_not_gear(client, user, book_club):
    """The menu says Reorder; Home keeps a small icon-only button with the same label and a tooltip."""
    BookClub.objects.create_with_admin(name="Second Club", admin_user=user)
    client.force_login(user)
    html = client.get(reverse("index")).content.decode()
    links = re.findall(rf'<a href="{reverse("dashboard_manage")}"[^>]*>.*?</a>', html, flags=re.DOTALL)
    assert len(links) >= 2  # menu (desktop and phone) plus Home
    for link in links:
        assert 'aria-label="Reorder your book clubs"' in link
        assert "fa-arrows-up-down" in link
        assert "fa-gear" not in link

    menu_links = [link for link in links if "pg-sidebar-manage" in link]
    assert menu_links
    for link in menu_links:
        assert "Reorder" in re.sub(r"<[^>]+>", "", link)

    heading = html.index('id="clubs-heading"')
    header = html[heading : html.index("</header>", heading)]
    home_link = next(link for link in links if link in header)
    assert 'title="Reorder your book clubs"' in home_link
    assert re.sub(r"<[^>]+>", "", home_link).strip() == ""


@pytest.mark.django_db
def test_account_nav_keeps_rare_pages_under_more(client, user):
    """Third-Party Accounts and MCP Clients sit in the More menu, not the main row."""
    client.force_login(user)
    html = client.get(reverse("account_profile")).content.decode()
    row = html[html.index('id="account-tabs"') : html.index('class="pg-dropdown pg-dropdown-end pg-account-more"')]
    more_start = html.index("pg-account-more")
    more = html[more_start : html.index("</details>", more_start)]
    for label in ("Profile", "Notifications", "Rating Scale", "Email", "Password"):
        assert f">{label}</a>" in row
    for label in ("Third-Party Accounts", "MCP Clients"):
        assert label not in row
        assert f">{label}</a>" in more


@pytest.mark.django_db
@pytest.mark.parametrize(("url_name", "more_active"), [("account_mcp_clients", True), ("account_profile", False)])
def test_more_reads_as_current_only_on_its_pages(client, user, url_name, more_active):
    """The More button is marked active when the page you're on lives under it."""
    client.force_login(user)
    response = client.get(reverse(url_name))
    assert response.status_code == HTTPStatus.OK
    html = response.content.decode()
    summary = re.search(r'<summary class="([^"]*)"', html[html.index("pg-account-more") :])
    assert summary
    assert ("pg-tab-active" in summary.group(1).split()) is more_active
