"""Isolated users, public OAuth clients and ephemeral signing keys."""

import pytest
from allauth.idp.oidc.models import Client
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.cache import cache

from core.models import BookClub, BookClubMembership, User
from mcp_auth.config import READ_SCOPE, WRITE_SCOPE
from mcp_auth.tests.test_oauth_lifecycle import ISSUER, REDIRECT, RESOURCE


@pytest.fixture(autouse=True)
def oauth_settings(settings):
    """Ephemeral signing material; no private keys are committed."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    settings.IDP_OIDC_PRIVATE_KEY = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    settings.MCP_OAUTH_ISSUER = ISSUER
    settings.MCP_RESOURCE_URL = RESOURCE
    settings.ALLOWED_HOSTS = ["testserver", "other-host.example"]
    cache.clear()


@pytest.fixture
def flow(client):
    """An existing user, two selectable clubs and a pre-registered public app."""
    user = User.objects.create_user(username="reader", email="reader@example.com")
    clubs = [BookClub.objects.create(name=f"Club {index}", shortcode=f"CLUB{index}") for index in range(2)]
    for club in clubs:
        BookClubMembership.objects.create(user=user, book_club=club)
    app = Client.objects.create(
        id="test-public-client",
        name="Test Reader",
        type=Client.Type.PUBLIC,
        scopes=f"{READ_SCOPE}\n{WRITE_SCOPE}",
        default_scopes=READ_SCOPE,
        grant_types="authorization_code\nrefresh_token",
        redirect_uris=REDIRECT,
    )
    client.force_login(user)
    return client, user, clubs, app
