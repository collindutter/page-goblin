"""Account settings coverage for listing and revoking MCP clients."""

from datetime import timedelta
from uuid import uuid4

import pytest
from allauth.idp.oidc.models import Client as OAuthClient
from allauth.idp.oidc.models import Token
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import BookClub, MCPClubGrant

pytestmark = pytest.mark.django_db


def _grant(membership, oauth_client) -> MCPClubGrant:
    return MCPClubGrant.objects.create(
        grant_id=uuid4().hex, membership=membership, book_club_id=membership.book_club_id, client=oauth_client
    )


def _token(grant, token_type, **fields: object) -> Token:
    token = Token(type=token_type, client=grant.client, user=grant.membership.user, **fields)
    token.set_grant_id(grant.pk)
    token.set_value(uuid4().hex)
    token.save()
    return token


def test_profile_links_to_mcp_setup_with_canonical_url(client, user, settings):
    """First-time users can find the setup instructions without an existing grant."""
    settings.MCP_PUBLIC_URL = "https://clubs.example"
    client.force_login(user)
    url = reverse("account_mcp_clients")
    assert f'href="{url}"' in client.get(reverse("account_profile")).text
    page = client.get(url)
    assert page.status_code == 200
    assert "No MCP clients are connected" in page.text
    assert "pi mcp add pagegoblin --url https://clubs.example/mcp" in page.text
    assert "pi mcp login pagegoblin" in page.text


def test_list_shows_only_own_live_credentials(client, membership, other_membership):
    """A refresh token or an unclaimed code is revocable even without an access token."""
    for name, owner, token_type, fields in (
        ("Refresh only", membership, Token.Type.REFRESH_TOKEN, {}),
        ("Pending consent code", membership, Token.Type.AUTHORIZATION_CODE, {"data": {"claimed": False}}),
        ("Spent code", membership, Token.Type.AUTHORIZATION_CODE, {"data": {"claimed": True}}),
        ("Other member's app", other_membership, Token.Type.ACCESS_TOKEN, {}),
        ("Expired app", membership, Token.Type.ACCESS_TOKEN, {"expires_at": timezone.now() - timedelta(hours=1)}),
    ):
        _token(_grant(owner, OAuthClient.objects.create(name=name)), token_type, **fields)
    client.force_login(membership.user)
    page = client.get(reverse("account_mcp_clients"))
    assert page.status_code == 200
    assert "Refresh only" in page.text
    assert "Pending consent code" in page.text
    assert "Spent code" not in page.text
    assert "Other member" not in page.text
    assert "Expired app" not in page.text


def test_revoke_is_csrf_post_and_scoped_to_account_and_client(membership, other_membership):
    """Revocation spans clubs, but preserves other clients, accounts and registrations."""
    oauth_client = OAuthClient.objects.create(name="My CLI")
    grant = _grant(membership, oauth_client)
    second_club = BookClub.objects.create_with_admin(name="Second club", admin_user=membership.user)
    second_grant = _grant(second_club.memberships.get(user=membership.user), oauth_client)
    _token(grant, Token.Type.ACCESS_TOKEN)
    _token(grant, Token.Type.REFRESH_TOKEN)
    _token(second_grant, Token.Type.REFRESH_TOKEN)
    _token(second_grant, Token.Type.AUTHORIZATION_CODE, data={"claimed": False})
    other_account = _grant(other_membership, oauth_client)
    other_client = _grant(membership, OAuthClient.objects.create(name="Another CLI"))
    protected_tokens = [_token(other_account, Token.Type.REFRESH_TOKEN), _token(other_client, Token.Type.ACCESS_TOKEN)]

    browser = Client(enforce_csrf_checks=True)
    browser.force_login(membership.user)
    list_url = reverse("account_mcp_clients")
    revoke_url = reverse("account_revoke_mcp_client", args=[oauth_client.pk])
    page = browser.get(list_url)
    assert page.text.count(f'action="{revoke_url}"') == 1
    assert 'name="csrfmiddlewaretoken"' in page.text
    assert "all clubs" in page.text
    assert browser.get(revoke_url).status_code == 405
    assert browser.post(revoke_url).status_code == 403
    assert Token.objects.count() == 6
    assert MCPClubGrant.objects.count() == 4

    result = browser.post(revoke_url, {"csrfmiddlewaretoken": browser.cookies["csrftoken"].value})
    assert result.status_code == 302
    assert result.headers["Location"] == list_url
    assert set(Token.objects.values_list("pk", flat=True)) == {token.pk for token in protected_tokens}
    assert set(MCPClubGrant.objects.values_list("pk", flat=True)) == {other_account.pk, other_client.pk}
    assert OAuthClient.objects.filter(pk=oauth_client.pk).exists()
    assert "My CLI" not in browser.get(list_url).text


def test_management_requires_login(client, membership):
    """Anonymous sessions can neither list nor revoke a user's grants."""
    grant = _grant(membership, OAuthClient.objects.create(name="My CLI"))
    token = _token(grant, Token.Type.ACCESS_TOKEN)
    for method, url in (
        (client.get, reverse("account_mcp_clients")),
        (client.post, reverse("account_revoke_mcp_client", args=[grant.client_id])),
    ):
        response = method(url)
        assert response.status_code == 302
        assert response.headers["Location"].startswith(reverse("account_login"))
    assert Token.objects.filter(pk=token.pk).exists()
    assert MCPClubGrant.objects.filter(pk=grant.pk).exists()
