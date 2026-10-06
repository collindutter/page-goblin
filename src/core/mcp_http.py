"""Authenticated personal MCP HTTP transport, composed with the Django website."""

import secrets
import uuid
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from django.conf import settings
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.responses import RedirectResponse
from starlette.routing import Mount, Route

from core.mcp_server import create_server, load_identity
from core.models import User

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.requests import Request
    from starlette.types import ASGIApp


MINIMUM_TOKEN_LENGTH = 32


class PersonalTokenVerifier(TokenVerifier):
    """Resolve the configured personal bearer to current database permissions."""

    async def verify_token(self, token: str) -> AccessToken | None:
        """Fail closed on invalid configuration, credentials or revoked membership."""
        expected = settings.MCP_BEARER_TOKEN
        username = settings.MCP_USERNAME
        if (
            not isinstance(expected, str)
            or len(expected) < MINIMUM_TOKEN_LENGTH
            or not isinstance(username, str)
            or not username
        ):
            return None
        if not secrets.compare_digest(token.encode(), expected.encode()):
            return None
        try:
            club_id = uuid.UUID(str(settings.MCP_CLUB_ID))
        except ValueError, TypeError, AttributeError:
            return None

        @sync_to_async(thread_sensitive=True)
        def resolve() -> AccessToken | None:
            user_id = User.objects.filter(username=username).values_list("pk", flat=True).first()
            if user_id is None:
                return None
            try:
                actor, club = load_identity(user_id, club_id)
            except ToolError:
                return None
            return AccessToken(
                token=token,
                subject=str(actor.pk),
                client_id="pagegoblin-personal",
                scopes=["pagegoblin"],
                claims={"book_club_id": str(club.pk)},
            )

        return await resolve()


async def _canonical_endpoint(_request: Request) -> RedirectResponse:
    """Preserve method and body when normalizing the optional trailing slash."""
    return RedirectResponse(url="/mcp", status_code=307)


def create_http_application(django_application: ASGIApp) -> Starlette:
    """Create one stateless SDK manager with authentication limited to /mcp."""
    allowed_hosts = [
        pattern
        for host in settings.ALLOWED_HOSTS
        if host and "*" not in host and not host.startswith(".")
        for pattern in (host, f"{host}:*")
    ]
    sdk_app = create_server().streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=list(settings.MCP_ALLOWED_ORIGINS),
        ),
    )
    secured_app = AuthenticationMiddleware(
        AuthContextMiddleware(RequireAuthMiddleware(sdk_app, required_scopes=["pagegoblin"])),
        backend=BearerAuthBackend(PersonalTokenVerifier()),
    )

    @asynccontextmanager
    async def lifespan(_application: Starlette) -> AsyncIterator[None]:
        async with sdk_app.router.lifespan_context(sdk_app):
            yield

    return Starlette(
        routes=[
            Route("/mcp", endpoint=secured_app),
            Route("/mcp/", endpoint=_canonical_endpoint, methods=["GET", "POST", "DELETE"]),
            Mount("/", app=django_application),
        ],
        lifespan=lifespan,
    )
