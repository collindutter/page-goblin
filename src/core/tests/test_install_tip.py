"""Tests for the iPhone Safari "Add to Home Screen" tip on the dashboard."""

import pytest
from django.urls import reverse

from core.install_tip import IOS_INSTALL_TIP_COOKIE, iphone_safari_version

SAFARI_18 = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
# Safari 26 keeps reporting iOS 18_6 as the OS but bumps the Safari version.
SAFARI_26 = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1"
)
CHROME_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1"
)
FIREFOX_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) FxiOS/133.0 Mobile/15E148 Safari/605.1.15"
)
INSTAGRAM_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/15E148 Instagram 350.0.0.0 (iPhone16,1; iOS 18_0; en_US)"
)
IPAD_SAFARI = (
    "Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
ANDROID_CHROME = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36"
)
DESKTOP_SAFARI = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Safari/605.1.15"
)

TIP_ID = 'id="ios-install-tip"'
BANNER_ID = 'id="pwa-install-banner"'
SHARE_ICON = "fa-arrow-up-from-bracket"
MORE_ICON = "fa-ellipsis"


class TestIphoneSafariVersion:
    """Only Safari on an iPhone counts."""

    @pytest.mark.parametrize(("user_agent", "expected"), [(SAFARI_18, 18), (SAFARI_26, 26)])
    def test_iphone_safari(self, user_agent, expected):
        """Safari on an iPhone returns its major version."""
        assert iphone_safari_version(user_agent) == expected

    @pytest.mark.parametrize(
        "user_agent",
        [CHROME_IOS, FIREFOX_IOS, INSTAGRAM_IOS, IPAD_SAFARI, ANDROID_CHROME, DESKTOP_SAFARI, ""],
    )
    def test_everything_else(self, user_agent):
        """Other iPhone browsers, in-app browsers, iPads, Android and desktop are not iPhone Safari."""
        assert iphone_safari_version(user_agent) is None


@pytest.mark.django_db
class TestDashboardInstallTip:
    """The dashboard shows the tip to iPhone Safari visitors until they dismiss it."""

    def _dashboard(self, client, user, user_agent) -> str:
        client.force_login(user)
        return client.get(reverse("index"), HTTP_USER_AGENT=user_agent).content.decode()

    @staticmethod
    def _tip(html: str) -> str:
        """Return just the tip's markup, so icons in the install modals don't count."""
        start = html.index(TIP_ID)
        return html[start : html.index("</aside>", start)]

    def test_older_safari_points_at_share(self, client, user):
        """Safari before 26 has Share in the bottom bar, so the tip names Share."""
        tip = self._tip(self._dashboard(client, user, SAFARI_18))
        assert SHARE_ICON in tip
        assert MORE_ICON not in tip
        assert "pg-ios-tip-more" not in tip

    def test_safari_26_points_at_three_dots(self, client, user):
        """Safari 26 hides Share behind the three dots, so the tip points there first."""
        tip = self._tip(self._dashboard(client, user, SAFARI_26))
        assert MORE_ICON in tip
        assert SHARE_ICON not in tip
        assert "pg-ios-tip-more" in tip

    def test_tip_replaces_old_banner_on_iphone_safari(self, client, user):
        """On iPhone Safari the tip replaces the generic install banner."""
        html = self._dashboard(client, user, SAFARI_18)
        assert BANNER_ID not in html

    def test_dismiss_sets_cookie_for_a_year(self, client, user):
        """The dismiss button stores the cookie the server checks."""
        tip = self._tip(self._dashboard(client, user, SAFARI_18))
        assert f"{IOS_INSTALL_TIP_COOKIE}=1; path=/; max-age=31536000" in tip

    def test_dismissed_tip_stays_hidden(self, client, user):
        """Once the cookie is set, neither the tip nor the old banner comes back."""
        client.cookies[IOS_INSTALL_TIP_COOKIE] = "1"
        html = self._dashboard(client, user, SAFARI_26)
        assert TIP_ID not in html
        assert BANNER_ID not in html

    @pytest.mark.parametrize("user_agent", [CHROME_IOS, ANDROID_CHROME, DESKTOP_SAFARI])
    def test_other_browsers_keep_old_banner(self, client, user, user_agent):
        """Everyone else keeps the existing install banner and gets no tip."""
        html = self._dashboard(client, user, user_agent)
        assert TIP_ID not in html
        assert BANNER_ID in html


@pytest.mark.django_db
class TestInstallAppSteps:
    """The step-by-step popup from Install App in the menu names the right Safari button."""

    @staticmethod
    def _steps(client, user, user_agent) -> str:
        client.force_login(user)
        html = client.get(reverse("index"), HTTP_USER_AGENT=user_agent).content.decode()
        start = html.index('id="pwa-ios-modal"')
        return html[start : html.index("</dialog>", start)]

    def test_safari_26_says_three_dots_then_share(self, client, user):
        """Safari 26 puts Share behind the three dots, so step one starts there."""
        steps = self._steps(client, user, SAFARI_26)
        assert "Tap the three dots, then Share" in steps
        assert MORE_ICON in steps
        assert "at the bottom of Safari" not in steps

    @pytest.mark.parametrize("user_agent", [SAFARI_18, CHROME_IOS, IPAD_SAFARI])
    def test_others_keep_share_steps(self, client, user, user_agent):
        """Older Safari and other iOS browsers keep the Share button step."""
        steps = self._steps(client, user, user_agent)
        assert "Tap the Share button" in steps
        assert SHARE_ICON in steps
        assert "three dots" not in steps


@pytest.mark.django_db
class TestNotificationSettingsInstallSteps:
    """Before the app is installed, notification settings send people to the install steps.

    The page shows one line and a "Get notifications" button that opens the Add to Home
    Screen steps, which name the right Safari button.
    """

    @staticmethod
    def _page(client, user, user_agent) -> str:
        client.force_login(user)
        return client.get(reverse("account_notifications"), HTTP_USER_AGENT=user_agent).content.decode()

    @staticmethod
    def _install_steps(html: str) -> str:
        start = html.index('id="pwa-ios-modal"')
        return html[start : html.index("</dialog>", start)]

    def test_line_and_button_point_to_install(self, client, user):
        """The notice is one line, and the button opens the install steps."""
        html = self._page(client, user, SAFARI_18)
        assert "Notifications work once Page Goblin is on your Home Screen." in html
        assert "btnText.textContent = 'Get notifications'" in html
        assert "handlePWAInstall()" in html

    def test_safari_26_steps_say_three_dots(self, client, user):
        """Safari 26 users get steps that start at the three dots."""
        steps = self._install_steps(self._page(client, user, SAFARI_26))
        assert "Tap the three dots, then Share" in steps
        assert MORE_ICON in steps

    @pytest.mark.parametrize("user_agent", [SAFARI_18, CHROME_IOS])
    def test_others_steps_keep_share_button(self, client, user, user_agent):
        """Older Safari and other iOS browsers keep the Share button step."""
        steps = self._install_steps(self._page(client, user, user_agent))
        assert "Tap the Share button" in steps
        assert SHARE_ICON in steps
        assert "three dots" not in steps
