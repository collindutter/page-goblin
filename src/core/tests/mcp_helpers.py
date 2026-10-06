"""Transport-principal fixtures for in-process MCP protocol tests."""

from mcp.server.auth.provider import AccessToken

from mcp_auth.config import READ_SCOPE, WRITE_SCOPE


def token_for(user_id, club_id):
    """Inject identity while leaving club and role authorization to production code."""
    return AccessToken(
        token="test",
        subject=str(user_id),
        client_id="test-client",
        scopes=[READ_SCOPE, WRITE_SCOPE],
        claims={"club_ids": [str(club_id)]},
    )
