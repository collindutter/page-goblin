"""Credential-bearing requests must not enter error telemetry."""

from typing import TYPE_CHECKING

import pytest
import sentry_sdk

from mcp_auth.telemetry import scrub_auth_event

if TYPE_CHECKING:
    from sentry_sdk.types import Event


@pytest.mark.parametrize(
    "path", ["/mcp", "/mcp/", "/identity/o/authorize", "/identity/o/api/token", "/identity/o/api/revoke"]
)
def test_auth_events_drop_credentials(path):
    """Keep exception locations while discarding bodies, messages and frame locals."""
    event: Event = {
        "request": {"url": f"https://pagegoblin.example{path}", "data": {"code_verifier": "secret-value"}},
        "breadcrumbs": {"values": [{"message": "secret-value"}]},
        "extra": {"value": "secret-value"},
        "message": "secret-value",
        "logentry": {"message": "secret-value"},
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "secret-value",
                    "stacktrace": {
                        "frames": [{"filename": "tokens.py", "lineno": 22, "vars": {"value": "secret-value"}}]
                    },
                }
            ]
        },
    }
    result = scrub_auth_event(event, {})
    assert "secret-value" not in str(result)
    exceptions = result.get("exception")
    assert exceptions is not None
    assert exceptions["values"][0]["type"] == "ValueError"
    assert exceptions["values"][0]["stacktrace"]["frames"] == [{"filename": "tokens.py", "lineno": 22}]


def test_non_auth_events_unchanged():
    """Unrelated application diagnostics keep their normal context."""
    event: Event = {"request": {"url": "https://pagegoblin.example/clubs/", "data": {"name": "Books"}}}
    assert scrub_auth_event(event, {}) == event


def test_sentry_installs_scrubber():
    """Both error and transaction pipelines use the production scrubber."""
    options = sentry_sdk.get_client().options
    assert options["before_send"] is scrub_auth_event
    assert options["before_send_transaction"] is scrub_auth_event
