"""Coverage for public registration attempt limits and unambiguous consent choices."""

from unittest.mock import patch

import pytest
from allauth.idp.oidc.views import ClientRegistrationView
from django.core.cache import cache
from django.urls import reverse

from core.mcp_oauth import ClubConsentForm
from core.models import BookClub

pytestmark = pytest.mark.django_db


@pytest.fixture
def registration_url():
    """Isolate the registration attempt and saved-client quotas."""
    cache.clear()
    yield reverse("idp:oidc:client_registration")
    cache.clear()


def test_rejected_registration_attempts_exhaust_peer_quota_before_allauth(client, registration_url):
    """Adapter-rejected clients count, and an untrusted forwarding header cannot reset the counter."""
    metadata = {
        "client_name": "Registration test",
        "redirect_uris": ["https://client.example/callback"],
        "token_endpoint_auth_method": "client_secret_basic",
    }
    for _ in range(3):
        rejected = client.post(registration_url, metadata, content_type="application/json", REMOTE_ADDR="192.0.2.1")
        assert rejected.status_code == 400
        assert "Use a public authorization-code client" in rejected.json()["error_description"]

    public_client = {**metadata, "token_endpoint_auth_method": "none"}
    with patch.object(ClientRegistrationView, "post", autospec=True) as upstream_post:
        limited = client.post(
            registration_url,
            public_client,
            content_type="application/json",
            REMOTE_ADDR="192.0.2.1",
            HTTP_X_FORWARDED_FOR="192.0.2.2",
        )
        upstream_post.assert_not_called()
    assert limited.status_code == 429
    assert limited.json()["error"] == "temporarily_unavailable"
    allowed = client.post(registration_url, public_client, content_type="application/json", REMOTE_ADDR="192.0.2.2")
    assert allowed.status_code == 201


@pytest.mark.parametrize("peer", ["", "invalid"])
def test_registration_requires_a_valid_peer_address(client, registration_url, peer):
    """Do not use X-Forwarded-For as a fallback when the transport peer is unavailable."""
    with patch.object(ClientRegistrationView, "post", autospec=True) as upstream_post:
        response = client.post(registration_url, REMOTE_ADDR=peer, HTTP_X_FORWARDED_FOR="192.0.2.2")
        upstream_post.assert_not_called()
    assert response.status_code == 403


def test_consent_choices_distinguish_same_named_clubs_without_join_codes(user, book_club):
    """The visible labels identify each club by its public ID, never its invitation code."""
    other = BookClub.objects.create_with_admin(name=book_club.name, admin_user=user)
    form = ClubConsentForm(user=user, requested_scopes=["club:read"])
    labels = {str(option.data["value"]): str(option.data["label"]) for option in form["club_id"].subwidgets}
    for club in (book_club, other):
        label = labels[str(club.pk)]
        assert label == f"{club.name} (club ID: {club.pk})"
    assert labels[str(book_club.pk)] != labels[str(other.pk)]
