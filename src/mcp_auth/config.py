"""Fail-closed canonical provider configuration shared with the MCP transport."""

from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

from allauth.core.internal import jwkkit
from cryptography.exceptions import UnsupportedAlgorithm
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

READ_SCOPE = "pagegoblin:read"
WRITE_SCOPE = "pagegoblin:write"
SCOPES = frozenset({READ_SCOPE, WRITE_SCOPE})
_MIN_RSA_BITS = 2048


@dataclass(frozen=True)
class OAuthConfig:
    """Canonical URLs, never derived from a request Host header."""

    issuer: str
    resource: str


def get_oauth_config() -> OAuthConfig | None:
    """Return usable canonical config, or None without breaking website boot.

    HTTP is allowed only for explicit localhost/loopback development with DEBUG.
    The issuer is an origin; the resource must be exactly its /mcp endpoint.
    A valid RSA signing secret is required even though MCP uses opaque tokens.
    Validation is bounded-cached by actual values, including override_settings.
    """
    return _validate_config(
        settings.MCP_OAUTH_ISSUER, settings.MCP_RESOURCE_URL, settings.IDP_OIDC_PRIVATE_KEY, debug=settings.DEBUG
    )


@lru_cache(maxsize=8)
def _validate_config(issuer: str, resource: str, private_key: str, *, debug: bool) -> OAuthConfig | None:
    try:
        parsed = urlsplit(issuer)
        valid_scheme = parsed.scheme == "https" or (
            debug and parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        )
        if (
            not valid_scheme
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or issuer != f"{parsed.scheme}://{parsed.netloc}"
            or resource != f"{issuer}/mcp"
            or parsed.port == 0
        ):
            return None
        URLValidator(schemes=["https", "http"])(issuer)
        key = jwkkit.load_pem(private_key)
        if key.key_size < _MIN_RSA_BITS:
            return None
    except ValueError, TypeError, ValidationError, UnsupportedAlgorithm:
        return None
    return OAuthConfig(issuer=issuer, resource=resource)
