"""Allauth hooks restricting the provider to the MCP resource."""

from typing import ClassVar
from urllib.parse import urlsplit

from allauth.idp.oidc.adapter import DefaultOIDCAdapter
from allauth.idp.oidc.models import Client
from django.core.exceptions import ValidationError

from mcp_auth.config import READ_SCOPE, SCOPES, WRITE_SCOPE, get_oauth_config


def is_mcp_client(client: Client | None) -> bool:
    """Reject unsafe registration settings even if changed through admin."""
    return bool(
        client
        and client.type == Client.Type.PUBLIC
        and not client.skip_consent
        and not client.allow_uri_wildcards
        and set(client.get_grant_types()) == {"authorization_code", "refresh_token"}
        and client.get_response_types() == ["code"]
        and READ_SCOPE in client.get_scopes()
        and set(client.get_scopes()).issubset(SCOPES)
        and client.get_default_scopes() == [READ_SCOPE]
    )


def exact_redirect_allowed(client: Client, uri: str) -> bool:
    """Exact registered URI, except a native IP loopback callback's port."""
    try:
        parsed = urlsplit(uri)
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or parsed.scheme not in {"https", "http"}
            or not parsed.hostname
            or parsed.port == 0
        ):
            return False
        if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "::1"}:
            return False
        for registered in client.get_redirect_uris():
            expected = urlsplit(registered)
            if uri == registered:
                return True
            if (
                parsed.scheme == expected.scheme == "http"
                and parsed.hostname == expected.hostname
                and parsed.hostname in {"127.0.0.1", "::1"}
                and not expected.username
                and not expected.password
                and not expected.fragment
                and parsed.path == expected.path
                and parsed.query == expected.query
            ):
                return True
    except ValueError:
        return False
    return False


class MCPOIDCAdapter(DefaultOIDCAdapter):
    """Canonical issuer, strictly bound audiences, accurate provider metadata."""

    scope_display: ClassVar[dict[str, str]] = {
        READ_SCOPE: "Read selected clubs",
        WRITE_SCOPE: "Make changes in selected clubs",
    }

    def get_issuer(self) -> str:
        """Never trust the incoming Host header for issuer identity."""
        config = get_oauth_config()
        if config is None:
            message = "MCP OAuth is not configured"
            raise ValueError(message)
        return config.issuer

    def validate_resource_uris(self, *, uris: list[str], **_kwargs: object) -> None:
        """Require the one canonical resource on every exchange."""
        config = get_oauth_config()
        if config is None or uris != [config.resource]:
            message = "The canonical MCP resource is required."
            raise ValidationError(message)

    def populate_server_metadata(self, data: dict[str, str | list[str]]) -> None:
        """Advertise only the endpoints and capabilities this provider exposes."""
        issuer = self.get_issuer()
        for key in ("authorization_endpoint", "token_endpoint", "revocation_endpoint", "jwks_uri"):
            value = data[key]
            if isinstance(value, str):
                data[key] = issuer + urlsplit(value).path
        for key in ("device_authorization_endpoint", "end_session_endpoint", "userinfo_endpoint"):
            data.pop(key, None)
        data.update(
            scopes_supported=sorted(SCOPES),
            grant_types_supported=["authorization_code", "refresh_token"],
            response_types_supported=["code"],
        )
