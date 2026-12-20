"""Canonical origin shared by OAuth discovery, authorization and token verification."""

from django.core.exceptions import ImproperlyConfigured
from pydantic import AnyHttpUrl, ValidationError


def canonical_origin(value: str, *, debug: bool) -> str:
    """Use the MCP SDK's URL normalization for both issuer and audience."""
    msg = "MCP_PUBLIC_URL must be an HTTPS origin, or a loopback HTTP origin during development."
    try:
        origin = AnyHttpUrl(value)
    except ValidationError as exc:
        raise ImproperlyConfigured(msg) from exc
    if (
        origin.username is not None
        or origin.password is not None
        or origin.path != "/"
        or origin.query is not None
        or origin.fragment is not None
        or (origin.scheme != "https" and not (debug and origin.host in {"localhost", "127.0.0.1", "[::1]"}))
    ):
        raise ImproperlyConfigured(msg)
    return str(origin).removesuffix("/")
