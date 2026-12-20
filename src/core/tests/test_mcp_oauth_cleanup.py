"""Coverage for the scheduled token and grant family cleanup."""

from datetime import timedelta
from uuid import uuid4

import pytest
from allauth.idp.oidc.models import Client, Token
from django.utils import timezone

from core.mcp_oauth_cleanup import cleanup_expired_oauth_grants
from core.models import MCPClubGrant, MCPSpentRefreshToken

pytestmark = pytest.mark.django_db


@pytest.fixture
def grant(membership):
    """Create sibling grant families for the same account, client and club."""
    client = Client.objects.create(name="Test MCP client")

    def make_grant() -> MCPClubGrant:
        return MCPClubGrant.objects.create(
            grant_id=uuid4().hex, client=client, membership=membership, book_club_id=membership.book_club_id
        )

    return make_grant


def _token(grant, token_type, expires_at, **data: object) -> Token:
    token = Token(type=token_type, client=grant.client, user=grant.membership.user, expires_at=expires_at, data=data)
    token.set_value(uuid4().hex)
    token.set_grant_id(grant.pk)
    token.save()
    return token


def test_cleanup_expired_oauth_grants(grant):
    """Prune by exact family, keeping pending codes, live credentials and usable replay evidence."""
    past = timezone.now() - timedelta(days=1)
    future = timezone.now() + timedelta(days=1)
    access, refresh, pending, expired, spent = (grant() for _ in range(5))
    grant()  # Revocation can leave a binding without any credentials.
    keep = [
        _token(access, Token.Type.ACCESS_TOKEN, future),
        _token(access, Token.Type.AUTHORIZATION_CODE, future, claimed=True),
        _token(refresh, Token.Type.REFRESH_TOKEN, None),
        _token(pending, Token.Type.AUTHORIZATION_CODE, future, claimed=False),
        _token(spent, Token.Type.AUTHORIZATION_CODE, future, claimed=True),
        # Unrelated tokens without a family must not poison the NOT IN subquery with NULL.
        Token.objects.create(type=Token.Type.ACCESS_TOKEN, hash=uuid4().hex),
    ]
    _token(refresh, Token.Type.ACCESS_TOKEN, past)
    _token(expired, Token.Type.AUTHORIZATION_CODE, past, claimed=False)
    _token(expired, Token.Type.REFRESH_TOKEN, past)
    Token.objects.create(type=Token.Type.INITIAL_ACCESS_TOKEN, hash=uuid4().hex, expires_at=past)

    for family in (refresh, expired):
        MCPSpentRefreshToken.objects.create(grant=family, token_hash=uuid4().hex)

    cleanup_expired_oauth_grants()

    assert set(Token.objects.values_list("pk", flat=True)) == {token.pk for token in keep}
    assert set(MCPClubGrant.objects.values_list("pk", flat=True)) == {access.pk, refresh.pk, pending.pk}
    assert list(MCPSpentRefreshToken.objects.values_list("grant_id", flat=True)) == [refresh.pk]
