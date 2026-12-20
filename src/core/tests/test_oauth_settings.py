"""Configuration used by OAuth discovery and bearer verification must agree."""

import pytest
from django.core.exceptions import ImproperlyConfigured

from page_goblin.oauth_settings import canonical_origin


@pytest.mark.parametrize(
    ("value", "expected"),
    [("https://PG.example:443/", "https://pg.example"), ("http://[::1]:8000", "http://[::1]:8000")],
)
def test_canonical_origin(value, expected):
    """Normalize host and default ports before publishing or comparing URLs."""
    assert canonical_origin(value, debug=True) == expected


@pytest.mark.parametrize("value", ["http://localhost", "https://pg.example/mcp", "https://user@pg.example"])
def test_production_requires_https_origin_only(value):
    """Reject origins which cannot identify the production authorization server."""
    with pytest.raises(ImproperlyConfigured, match="MCP_PUBLIC_URL"):
        canonical_origin(value, debug=False)
