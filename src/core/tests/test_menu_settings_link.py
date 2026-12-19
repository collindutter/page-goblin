"""The menu links straight to account settings, and the Notifications page is trimmed."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from core.tests.test_design_system import Elements


def _settings_links(html: str) -> list:
    return [a for a in Elements(html).select("a") if "data-settings-link" in a]


@pytest.mark.django_db
def test_menu_has_settings_link_next_to_your_name(client, user):
    """Every signed-in page's menu links to account settings."""
    client.force_login(user)
    response = client.get(reverse("index"))
    assert response.status_code == HTTPStatus.OK
    links = _settings_links(response.content.decode())
    assert links
    assert all(link.get("href") == reverse("account_profile") for link in links)
    assert all(link.get("aria-current") is None for link in links)


@pytest.mark.django_db
@pytest.mark.parametrize("url_name", ["account_profile", "account_notifications", "account_email"])
def test_settings_link_is_current_on_account_pages(client, user, url_name):
    """The Settings link reads as the current page anywhere in account settings."""
    client.force_login(user)
    response = client.get(reverse(url_name))
    assert response.status_code == HTTPStatus.OK
    links = _settings_links(response.content.decode())
    assert links
    assert all(link.get("aria-current") == "page" for link in links)


@pytest.mark.django_db
def test_notifications_page_drops_how_it_works_and_offers_next_steps(client, user):
    """No "How it works" box; when push can't work yet, the button offers the next step."""
    client.force_login(user)
    html = client.get(reverse("account_notifications")).content.decode()
    assert "How it works" not in html
    assert 'id="push-actions"' in html
    assert "btnText.textContent = 'Blocked'" not in html
    assert "btnText.textContent = 'Not Available'" not in html
    assert "Notifications work once Page Goblin is on your Home Screen." in html
    assert "btnText.textContent = 'Get notifications'" in html
    assert "handlePWAInstall()" in html
    assert "btnText.textContent = 'Check again'" in html
