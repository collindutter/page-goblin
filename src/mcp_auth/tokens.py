"""MCP TokenVerifier backed by allauth's hashed tokens and durable approvals."""

from allauth.idp.oidc.adapter import get_adapter
from allauth.idp.oidc.models import Token
from asgiref.sync import sync_to_async
from django.utils import timezone
from mcp.server.auth.provider import AccessToken, TokenVerifier

from mcp_auth.adapter import is_mcp_client
from mcp_auth.config import READ_SCOPE, SCOPES, get_oauth_config
from mcp_auth.models import Credential


def load_access_token(value: str) -> AccessToken | None:
    """Recheck revocation, audience, user and approval on every HTTP request."""
    config = get_oauth_config()
    if config is None:
        return None
    token = Token.objects.select_related("user", "client").lookup(Token.Type.ACCESS_TOKEN, value)
    if (
        token is None
        or token.expires_at is None
        or token.get_resources() != [config.resource]
        or not token.user
        or not token.user.is_active
        or token.user.is_demo
        or not is_mcp_client(token.client)
    ):
        return None
    credential = (
        Credential.objects.select_related("grant")
        .filter(
            hash=get_adapter().hash_token(value),
            kind=Token.Type.ACCESS_TOKEN,
            expires_at__gt=timezone.now(),
            grant__revoked_at__isnull=True,
            grant__user=token.user,
            grant__client=token.client,
            grant__resource=config.resource,
        )
        .first()
    )
    if credential is None or (token.data or {}).get("grant_id") != str(credential.grant.pk):
        return None
    scopes = token.get_scopes()
    if READ_SCOPE not in scopes or not set(scopes).issubset(set(credential.grant.scopes) & SCOPES):
        return None
    return AccessToken(
        token=value,
        subject=str(token.user.pk),
        client_id=str(token.client_id),
        scopes=scopes,
        expires_at=int(token.expires_at.timestamp()),
        resource=config.resource,
        claims={"club_ids": credential.grant.club_ids, "grant_id": str(credential.grant.pk), "iss": config.issuer},
    )


class OAuthTokenVerifier(TokenVerifier):
    """Async verifier suitable for the MCP SDK bearer middleware."""

    async def verify_token(self, token: str) -> AccessToken | None:
        """Use Django's sync thread for the database and settings checks."""
        return await sync_to_async(load_access_token)(token)
