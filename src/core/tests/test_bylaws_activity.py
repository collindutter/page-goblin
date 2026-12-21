"""Activity feed entries when club bylaws change (issue #585)."""

import pytest
from actstream.models import Action
from django.urls import reverse


def _save_bylaws(client, book_club, text: str) -> None:
    url = reverse("book_club_config", kwargs={"book_club_id": book_club.id})
    client.post(url, {"save_general": "1", "name": book_club.name, "bylaws": text})


def _verbs() -> list[str]:
    return list(Action.objects.order_by("timestamp").values_list("verb", flat=True))


@pytest.mark.django_db
class TestBylawsActivity:
    """Each real change to the bylaws leaves one entry in the club's activity feed."""

    def test_adding_bylaws_logs_activity(self, client, user, book_club):
        """First bylaws for a club read as added."""
        client.force_login(user)
        Action.objects.all().delete()
        _save_bylaws(client, book_club, "No spoilers.")
        action = Action.objects.get()
        assert action.verb == "added club bylaws"
        assert action.actor == user
        assert action.action_object == book_club

    def test_changing_bylaws_logs_activity(self, client, user, book_club):
        """Changing existing bylaws reads as updated."""
        book_club.bylaws = "No spoilers."
        book_club.save()
        client.force_login(user)
        Action.objects.all().delete()
        _save_bylaws(client, book_club, "No spoilers. Bring snacks.")
        assert _verbs() == ["updated the club bylaws"]

    def test_clearing_bylaws_logs_activity(self, client, user, book_club):
        """Emptying the box reads as removed."""
        book_club.bylaws = "No spoilers."
        book_club.save()
        client.force_login(user)
        Action.objects.all().delete()
        _save_bylaws(client, book_club, "   ")
        assert _verbs() == ["removed the club bylaws"]

    def test_saving_without_changes_logs_nothing(self, client, user, book_club):
        """Pressing Save on the same text adds no entry."""
        book_club.bylaws = "No spoilers."
        book_club.save()
        client.force_login(user)
        Action.objects.all().delete()
        _save_bylaws(client, book_club, "No spoilers.\r\n")
        assert _verbs() == []

    def test_refused_save_logs_nothing(self, client, other_user, book_club, other_membership):
        """A regular member's refused POST leaves no trace."""
        client.force_login(other_user)
        Action.objects.all().delete()
        _save_bylaws(client, book_club, "Member rules")
        assert _verbs() == []

    def test_entry_shows_in_club_activity_feed(self, client, user, book_club):
        """The entry shows on the club's activity page with who made the change."""
        client.force_login(user)
        _save_bylaws(client, book_club, "No spoilers.")
        response = client.get(reverse("activity_list", kwargs={"book_club_id": book_club.id}))
        html = response.content.decode()
        assert "added club bylaws" in html
        assert user.username in html
