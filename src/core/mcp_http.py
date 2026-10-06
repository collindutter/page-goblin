"""OAuth-protected MCP transport composed with the Django website."""

import json
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from django.conf import settings
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.routes import build_resource_metadata_url, cors_middleware
from mcp.server.streamable_http_manager import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Mount, Route

from core.mcp_server import READ_SCOPE, WRITE_SCOPE, WRITE_TOOLS, create_server
from mcp_auth.config import get_oauth_config
from mcp_auth.tokens import OAuthTokenVerifier

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

    from mcp_auth.config import OAuthConfig


def _is_write_call(body: bytes) -> bool:
    try:
        message = json.loads(body)
    except ValueError, UnicodeDecodeError:
        return False
    if not isinstance(message, dict) or message.get("method") != "tools/call":
        return False
    params = message.get("params")
    return isinstance(params, dict) and isinstance(params.get("name"), str) and params["name"] in WRITE_TOOLS


class WriteScopeMiddleware:
    """Return an OAuth step-up challenge before dispatching a write tool."""

    def __init__(self, app: ASGIApp, metadata_url: AnyHttpUrl | None) -> None:
        """Require bounded bodies upstream and an authenticated read principal."""
        self.app = app
        self.metadata_url = metadata_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Tools independently enforce scopes, including non-HTTP invocations."""
        if scope["method"] != "POST" or WRITE_SCOPE in scope["auth"].scopes:
            await self.app(scope, receive, send)
            return
        body = await Request(scope, receive).body()
        if _is_write_call(body):
            challenge = f'Bearer error="insufficient_scope", scope="{READ_SCOPE} {WRITE_SCOPE}"'
            if self.metadata_url:
                challenge += f', resource_metadata="{self.metadata_url}"'
            response = JSONResponse(
                {"error": "insufficient_scope", "error_description": "Reconnect and approve write access."},
                status_code=403,
                headers={"WWW-Authenticate": challenge, "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        pending = True

        async def replay() -> Message:
            nonlocal pending
            if pending:
                pending = False
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


async def _canonical_endpoint(_request: Request) -> RedirectResponse:
    """Preserve method and body when normalizing the optional trailing slash."""
    return RedirectResponse(url="/mcp", status_code=307)


def _discovery_routes(config: OAuthConfig) -> list[Route]:
    async def metadata(_request: Request) -> JSONResponse:
        # Keep the issuer exact: AnyHttpUrl adds a slash to origin-only URLs.
        return JSONResponse(
            {
                "resource": config.resource,
                "authorization_servers": [config.issuer],
                "scopes_supported": [READ_SCOPE],
                "bearer_methods_supported": ["header"],
                "resource_name": "PageGoblin",
            }
        )

    return [
        Route(
            "/.well-known/oauth-protected-resource/mcp",
            endpoint=cors_middleware(metadata, ["GET", "OPTIONS"]),
            methods=["GET", "OPTIONS"],
        )
    ]


def create_http_application(django_application: ASGIApp) -> Starlette:
    """Keep website startup independent of provider secrets and database state."""
    config = get_oauth_config()
    resource_url = AnyHttpUrl(config.resource) if config else None
    metadata_url = build_resource_metadata_url(resource_url) if resource_url else None
    discovery_routes = _discovery_routes(config) if config else []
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
    scoped_app = RequestBodyLimitMiddleware(
        WriteScopeMiddleware(sdk_app, metadata_url), max_body_size=DEFAULT_MAX_REQUEST_BODY_SIZE
    )
    secured_app = AuthenticationMiddleware(
        AuthContextMiddleware(
            RequireAuthMiddleware(scoped_app, required_scopes=[READ_SCOPE], resource_metadata_url=metadata_url)
        ),
        backend=BearerAuthBackend(OAuthTokenVerifier()),
    )

    @asynccontextmanager
    async def lifespan(_application: Starlette) -> AsyncIterator[None]:
        async with sdk_app.router.lifespan_context(sdk_app):
            yield

    return Starlette(
        routes=[
            *discovery_routes,
            Route("/mcp", endpoint=secured_app),
            Route("/mcp/", endpoint=_canonical_endpoint, methods=["GET", "POST", "DELETE"]),
            Mount("/", app=django_application),
        ],
        lifespan=lifespan,
    )
