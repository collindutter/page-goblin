"""Exclude requests that can carry OAuth credentials from Sentry telemetry."""

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from sentry_sdk import get_isolation_scope

if TYPE_CHECKING:
    from sentry_sdk._types import Event, Hint, Log, SamplingContext

_SENSITIVE_ATTRIBUTE = "page_goblin.sensitive_request"


def _sensitive_path(path: str) -> bool:
    return path in {"/accounts", "/identity", "/mcp"} or path.startswith(("/accounts/", "/identity/", "/mcp/"))


def _drop_event(_event: Event, _hint: Hint) -> None:
    return None


def sample_trace(context: SamplingContext) -> float:
    """Reject OAuth requests before Sentry starts tracing or trace-lifecycle profiling."""
    path = context.get("asgi_scope", {}).get("path") or context.get("wsgi_environ", {}).get("PATH_INFO", "")
    if _sensitive_path(path):
        # Logs bypass event processors, and errors are captured even for unsampled traces.
        scope = get_isolation_scope()
        scope.set_attribute(_SENSITIVE_ATTRIBUTE, value=True)
        scope.add_event_processor(_drop_event)
        return 0.0
    parent_sampled = context.get("parent_sampled")
    return 1.0 if parent_sampled is None else float(parent_sampled)


def filter_event(event: Event, _hint: Hint) -> Event | None:
    """Also protect events for HTTP methods that don't start a Sentry transaction."""
    url = event.get("request", {}).get("url")
    if isinstance(url, str):
        try:
            if _sensitive_path(urlsplit(url).path):
                return None
        except ValueError:
            # Never send a request we cannot classify.
            return None
    return event


def filter_log(log: Log, _hint: Hint) -> Log | None:
    """Drop structured logs marked by the request's isolation scope before batching."""
    return None if _SENSITIVE_ATTRIBUTE in log["attributes"] else log
