"""Decide when to show the iPhone Safari "Add to Home Screen" tip."""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from django.http import HttpRequest

IOS_INSTALL_TIP_COOKIE = "pg_ios_install_tip_dismissed"

# Safari 26 moved Share behind the "..." button next to the address bar.
SAFARI_MORE_MENU_VERSION = 26

_SAFARI_VERSION = re.compile(r"Version/(\d+)")
# Other iOS browsers and in-app browsers that put "Safari/" in their user agent.
_OTHER_IOS_BROWSERS = re.compile(
    r"CriOS|FxiOS|EdgiOS|OPiOS|OPT/|GSA/|DuckDuckGo|YaBrowser|FBAN|FBAV|Instagram|Line/|Snapchat|Twitter|LinkedInApp"
)


def iphone_safari_version(user_agent: str) -> int | None:
    """Return Safari's major version if the user agent is Safari on an iPhone, else None."""
    if "iPhone" not in user_agent or "Safari/" not in user_agent or _OTHER_IOS_BROWSERS.search(user_agent):
        return None
    match = _SAFARI_VERSION.search(user_agent)
    return int(match.group(1)) if match else None


@dataclass(frozen=True)
class IOSInstallTip:
    """What the dashboard needs to know about the install tip."""

    is_iphone_safari: bool
    show: bool
    uses_more_menu: bool
    cookie_name: str = IOS_INSTALL_TIP_COOKIE


def ios_install_tip(request: HttpRequest) -> IOSInstallTip:
    """Work out whether to show the tip, and which Safari layout it should point at."""
    version = iphone_safari_version(request.headers.get("User-Agent", ""))
    if version is None:
        return IOSInstallTip(is_iphone_safari=False, show=False, uses_more_menu=False)
    return IOSInstallTip(
        is_iphone_safari=True,
        show=IOS_INSTALL_TIP_COOKIE not in request.COOKIES,
        uses_more_menu=version >= SAFARI_MORE_MENU_VERSION,
    )


def safari_uses_more_menu(request: HttpRequest) -> bool:
    """Return True when the visitor is on iPhone Safari 26 or later, where Share sits behind the three dots."""
    version = iphone_safari_version(request.headers.get("User-Agent", ""))
    return version is not None and version >= SAFARI_MORE_MENU_VERSION
