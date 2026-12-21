"""Rendered navigation and account-layout polish contracts."""

from http import HTTPStatus

import pytest
from allauth.account.models import EmailAddress
from django.urls import reverse

from core.tests.test_design_system import Elements


@pytest.mark.parametrize(
    "route",
    [
        "account_profile",
        "account_notifications",
        "account_email",
        "account_change_password",
        "socialaccount_connections",
    ],
)
def test_account_pages_use_current_page_navigation(client, user, route):
    """Page links expose their selected state without implying radio-tab behavior."""
    client.force_login(user)
    response = client.get(reverse(route))
    assert response.status_code == HTTPStatus.OK
    elements = Elements(response.content.decode())
    assert any(nav.get("aria-label") == "Account settings" for nav in elements.select("nav"))
    account_links = [a for a in elements.select("a") if "pg-tab" in str(a.get("class", "")).split()]
    assert [a["href"] for a in account_links if a.get("aria-current") == "page"] == [reverse(route)]
    assert all("role" not in a for a in account_links)
    assert not any(attrs.get("role") == "tablist" for _, attrs in elements.tags)
    assert any("pg-account-content" in str(div.get("class", "")).split() for div in elements.select("div"))


def test_password_navigation_stays_selected_when_setting_first_password(client, user):
    """Accounts without passwords redirect to Set Password within the same section."""
    user.set_unusable_password()
    user.save(update_fields=["password"])
    client.force_login(user)
    response = client.get(reverse("account_change_password"), follow=True)
    assert response.status_code == HTTPStatus.OK
    assert response.request["PATH_INFO"] == reverse("account_set_password")
    elements = Elements(response.content.decode())
    account_links = [a for a in elements.select("a") if "pg-tab" in str(a.get("class", "")).split()]
    assert [a["href"] for a in account_links if a.get("aria-current") == "page"] == [
        reverse("account_change_password"),
    ]


def test_empty_dashboard_has_no_empty_club_section(client, user):
    """With no club, Home shows onboarding and no empty club or ranking section."""
    client.force_login(user)
    response = client.get(reverse("index"))
    elements = Elements(response.content.decode())
    assert not any(section.get("aria-labelledby") == "clubs-heading" for section in elements.select("section"))
    # Someone with no club has rated nothing, so the ranking card waits too (issue #658)
    assert not any(section.get("aria-labelledby") == "ranking-heading" for section in elements.select("section"))
    assert "pg-dashboard-onboarding" in response.content.decode()


def test_populated_dashboard_retains_club_section(client, user, book_club):
    """The empty-state adjustment never hides existing clubs."""
    client.force_login(user)
    response = client.get(reverse("index"))
    elements = Elements(response.content.decode())
    assert any(section.get("aria-labelledby") == "clubs-heading" for section in elements.select("section"))
    assert book_club.name in response.content.decode()


def test_switcher_separates_clubs_from_dashboard_actions(client, user, book_club):
    """Native disclosure and current club survive the menu grouping change."""
    client.force_login(user)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    elements = Elements(response.content.decode())
    assert any("pg-club-switcher" in str(details.get("class", "")).split() for details in elements.select("details"))
    assert any("pg-menu-divider" in str(li.get("class", "")).split() for li in elements.select("li"))
    club_links = [a for a in elements.select("a") if a.get("href") == reverse("book_club_detail", args=[book_club.id])]
    assert club_links
    assert all(a.get("aria-current") == "page" for a in club_links)


def _classes(attrs: dict[str, str | None]) -> list[str]:
    """Split an element's class attribute."""
    return str(attrs.get("class", "")).split()


def test_email_page_puts_badges_under_each_address(client, user):
    """Each address keeps its badges on a line of their own, so long addresses don't break rows."""
    EmailAddress.objects.create(user=user, email="test@example.com", verified=True, primary=True)
    EmailAddress.objects.create(user=user, email="a.much.longer.backup.address@example.com", verified=False)
    client.force_login(user)
    response = client.get(reverse("account_email"))
    assert response.status_code == HTTPStatus.OK
    html = response.content.decode()
    elements = Elements(html)
    spans = elements.select("span")
    assert sum("pg-email-option" in _classes(span) for span in spans) == 2
    assert sum("pg-email-badges" in _classes(span) for span in spans) == 2
    for address in ("test@example.com", "a.much.longer.backup.address@example.com"):
        assert f'<span class="pg-email-address">{address}</span>' in html


def test_email_page_actions_share_one_row_with_quiet_resend(client, user):
    """Re-send is an outline button, not a second loud color beside Remove."""
    EmailAddress.objects.create(user=user, email="test@example.com", verified=False, primary=True)
    client.force_login(user)
    response = client.get(reverse("account_email"))
    elements = Elements(response.content.decode())
    assert any("pg-email-actions" in _classes(div) for div in elements.select("div"))
    buttons = {attrs.get("name"): _classes(attrs) for attrs in elements.select("button")}
    assert "pg-btn-outline" in buttons["action_send"]
    assert "pg-btn-secondary" not in buttons["action_send"]
    assert "pg-btn-error" in buttons["action_remove"]
    assert all("pg-btn-sm" in buttons[name] for name in ("action_primary", "action_send", "action_remove"))
