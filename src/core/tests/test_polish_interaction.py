"""Persistence checks paired with the rendered-template interaction browser tests."""

import json
from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import GoblinProfile, User


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Bookworm", "  Shelf Goblin  ", "G" * 60])
def test_polish_interaction_goblin_name_survives_reload(client, name):
    """The signal emitted by the editor updates only the current user's profile."""
    user = User.objects.create_user(username="polish-reader", password="test-password")
    other = User.objects.create_user(username="other-reader", password="test-password")
    other_profile = GoblinProfile.objects.create(user=other, name="Other Goblin")
    client.force_login(user)
    response = client.patch(
        reverse("pet_goblin"),
        data=json.dumps({"goblinname": name, "goblindraft": name, "editing": True}),
        content_type="application/json",
        HTTP_DATASTAR_REQUEST="true",
    )
    assert response.status_code == HTTPStatus.OK
    expected = name.strip()[:50]
    assert GoblinProfile.objects.get(user=user).name == expected
    assert response.context_data["goblin_profile"].name == expected
    response = client.get(reverse("pet_goblin"))
    assert response.status_code == HTTPStatus.OK
    assert response.context_data["goblin_profile"].name == expected
    other_profile.refresh_from_db()
    assert other_profile.name == "Other Goblin"


@pytest.mark.django_db
def test_polish_interaction_empty_goblin_name_keeps_saved_name(client):
    """Blank names cannot overwrite a saved name even if native validation is bypassed."""
    user = User.objects.create_user(username="polish-reader", password="test-password")
    profile = GoblinProfile.objects.create(user=user, name="Bookworm")
    client.force_login(user)
    response = client.patch(
        reverse("pet_goblin"),
        data=json.dumps({"goblinname": "   "}),
        content_type="application/json",
        HTTP_DATASTAR_REQUEST="true",
    )
    assert response.status_code == HTTPStatus.OK
    profile.refresh_from_db()
    assert profile.name == "Bookworm"
