"""Keep OAuth credentials out of error and transaction events."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from sentry_sdk.types import Event, Hint

_AUTH_PATHS = frozenset({"/mcp", "/mcp/", "/identity/o/authorize", "/identity/o/api/token", "/identity/o/api/revoke"})


def scrub_auth_event(event: Event, _hint: Hint) -> Event:
    """Preserve stack locations, but omit request data and credential-bearing locals."""
    request = event.get("request") or {}
    url = request.get("url")
    if not isinstance(url, str) or urlsplit(url).path not in _AUTH_PATHS:
        return event
    for key in ("request", "breadcrumbs", "extra", "logentry", "message"):
        event.pop(key, None)
    for exception in (event.get("exception") or {}).get("values", []):
        exception["value"] = "OAuth request failed"
        for frame in (exception.get("stacktrace") or {}).get("frames", []):
            frame.pop("vars", None)
    return event
