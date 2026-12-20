"""OAuth-protected MCP HTTP transport, composed with the Django website."""

from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import TYPE_CHECKING

from allauth.idp.oidc.models import Token
from asgiref.sync import sync_to_async
from django.conf import settings
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.routes import build_resource_metadata_url, create_protected_resource_routes
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Mount, Route

from core.mcp_oauth import SCOPES, get_grant_club_id, resource_url
from core.mcp_server import SCOPE_CHALLENGE, create_server

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.requests import Request
    from starlette.types import ASGIApp, Message, Receive, Scope, Send


MAX_TOKEN_LENGTH = 4096


class AllauthTokenVerifier:
    """Verify a stored, unexpired access token for this exact MCP resource."""

    async def verify_token(self, token: str) -> AccessToken | None:
        """Resolve the grant's club and reload membership on every request."""
        if not token or len(token) > MAX_TOKEN_LENGTH:
            return None
        return await _resolve_access_token(token)


@sync_to_async
def _resolve_access_token(token: str) -> AccessToken | None:
    stored = Token.objects.lookup(Token.Type.ACCESS_TOKEN, token)
    resource = resource_url()
    if stored is None or not stored.user_id or not stored.client_id or stored.get_resources() != [resource]:
        return None
    club_id = get_grant_club_id(stored)
    if club_id is None:
        return None
    return AccessToken(
        token=token,
        client_id=stored.client_id,
        subject=str(stored.user_id),
        scopes=stored.get_scopes(),
        expires_at=int(stored.expires_at.timestamp()) if stored.expires_at else None,
        resource=resource,
        claims={"book_club_id": str(club_id)},
    )


class ScopeChallengeMiddleware:
    """Turn a tool's explicit scope denial into the OAuth HTTP step-up challenge."""

    def __init__(self, app: ASGIApp, metadata_url: AnyHttpUrl) -> None:
        """Use the same discovery URL as the endpoint's authentication middleware."""
        self.app = app
        self.metadata_url = metadata_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Replace only marked stateless JSON successes, never streams or SDK errors."""
        challenged = False

        async def send_response(message: Message) -> None:
            nonlocal challenged
            if (
                message["type"] == "http.response.start"
                and message["status"] == HTTPStatus.OK
                and scope["method"] == "POST"
                and (b"content-type", b"application/json") in message.get("headers", [])
                and (scopes := scope.get(SCOPE_CHALLENGE))
            ):
                challenged = True
                response = JSONResponse(
                    {"error": "insufficient_scope", "error_description": "Additional club permission required."},
                    status_code=403,
                    headers={
                        "WWW-Authenticate": (
                            f'Bearer error="insufficient_scope", scope="{scopes}", '
                            f'resource_metadata="{self.metadata_url}"'
                        ),
                    },
                )
                await response(scope, receive, send)
            elif not challenged:
                await send(message)

        await self.app(scope, receive, send_response)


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
    resource = AnyHttpUrl(resource_url())
    metadata_url = build_resource_metadata_url(resource)
    secured_app = AuthenticationMiddleware(
        AuthContextMiddleware(
            RequireAuthMiddleware(
                ScopeChallengeMiddleware(sdk_app, metadata_url), required_scopes=[], resource_metadata_url=metadata_url
            )
        ),
        backend=BearerAuthBackend(AllauthTokenVerifier()),
    )

    @asynccontextmanager
    async def lifespan(_application: Starlette) -> AsyncIterator[None]:
        async with sdk_app.router.lifespan_context(sdk_app):
            yield

    return Starlette(
        routes=[
            *create_protected_resource_routes(
                resource_url=resource,
                authorization_servers=[AnyHttpUrl(settings.MCP_PUBLIC_URL)],
                scopes_supported=list(SCOPES),
                resource_name="PageGoblin",
            ),
            Route("/mcp", endpoint=secured_app),
            Route("/mcp/", endpoint=_canonical_endpoint, methods=["GET", "POST", "DELETE"]),
            Mount("/", app=django_application),
        ],
        lifespan=lifespan,
    )
