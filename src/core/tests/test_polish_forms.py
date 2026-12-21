"""Rendered task forms and settings feedback contracts."""

from html.parser import HTMLParser
from http import HTTPStatus

import pytest
from django.urls import reverse


class SettingsFormParser(HTMLParser):
    """Collect successful hidden controls without an activated submit button."""

    def __init__(self, html) -> None:
        """Parse the rendered settings forms."""
        super().__init__()
        self.forms = {}
        self.current_form = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        """Record form identifiers and hidden inputs."""
        attributes = dict(attrs)
        if tag == "form":
            self.current_form = attributes.get("id")
            if self.current_form:
                self.forms[self.current_form] = {}
        elif tag == "input" and self.current_form and attributes.get("type") == "hidden":
            self.forms[self.current_form][attributes["name"]] = attributes.get("value", "")

    def handle_endtag(self, tag):
        """Stop collecting when a form closes."""
        if tag == "form":
            self.current_form = None


@pytest.mark.parametrize("datastar", [False, True])
@pytest.mark.parametrize(
    ("form_id", "fields", "feedback"),
    [
        ("metadata-form", {"name": "Renamed reading club"}, 'Book club renamed to "Renamed reading club"!'),
        ("picture-form", {}, "Book club picture updated successfully!"),
        (
            "preferences-form",
            {"rating_scale_type": "ten_point", "show_ratings_before_closed": "on"},
            "Preferences updated successfully!",
        ),
        (
            "voting-polls-form",
            {
                "voting_permission_type": "free",
                "poll_suggestor_type": "one_per_member",
                "suggestor_permission_type": "free",
            },
            "Voting and polls configuration updated successfully!",
        ),
    ],
)
def test_settings_save_announces_rendered_form_operation(client, user, book_club, datastar, form_id, fields, feedback):
    """Each form carries its operation and saves with native or Datastar POST."""
    client.force_login(user)
    url = reverse("book_club_config", args=[book_club.id])
    rendered = client.get(url)
    controls = SettingsFormParser(rendered.content.decode()).forms[form_id]
    operations = [name for name in controls if name.startswith("save_")]
    assert len(operations) == 1
    payload = controls | fields
    response = client.post(url, payload, headers={"Datastar-Request": "true"} if datastar else {})
    if datastar:
        assert response.status_code == HTTPStatus.OK
        assert response["Content-Type"].startswith("text/html")
        saved = response
    else:
        assert response.status_code == HTTPStatus.FOUND
        assert response["Location"] == url
        saved = client.get(url)
    assert saved.context["messages"] == []
    assert [str(message) for message in saved.context["settings_messages"]] == [feedback]
    html = saved.content.decode()
    assert 'id="settings-feedback"' in html
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    assert 'data-init__delay.5s="el.remove()"' not in html
    book_club.refresh_from_db()
    if form_id == "metadata-form":
        assert book_club.name == fields["name"]
    elif form_id == "preferences-form":
        assert book_club.get_configuration().rating_scale_type == "ten_point"
    elif form_id == "voting-polls-form":
        assert book_club.get_configuration().poll_suggestor_type == "one_per_member"
    assert client.get(url).context["settings_messages"] == []


def test_invalid_settings_keep_errors_without_success(client, user, book_club):
    """A failed save does not announce success or modify the club."""
    client.force_login(user)
    response = client.post(reverse("book_club_config", args=[book_club.id]), {"save_metadata": "1", "name": ""})
    assert response.status_code == HTTPStatus.OK
    assert response.context["metadata_form"].errors
    assert response.context["settings_messages"] == []
    assert 'role="alert"' in response.content.decode()
    book_club.refresh_from_db()
    assert book_club.name == "Test Book Club"


def test_member_settings_remain_readonly(client, user, other_user, book_club, other_membership):
    """The feedback change does not widen settings modification permission."""
    other_membership.make_manager(changed_by_user=user)
    client.force_login(other_user)
    url = reverse("book_club_config", args=[book_club.id])
    assert SettingsFormParser(client.get(url).content.decode()).forms == {}
    response = client.post(url, {"save_metadata": "1", "name": "Not allowed"}, follow=True)
    assert "don't have permission" in str(response.context["settings_messages"][0])
    book_club.refresh_from_db()
    assert book_club.name == "Test Book Club"


def test_settings_choices_have_named_groups(client, user, book_club):
    """Settings radio labels have native legends and readable shared help."""
    client.force_login(user)
    html = client.get(reverse("book_club_config", args=[book_club.id])).content.decode()
    assert html.count('<fieldset class="pg-form-control">') == 4
    assert html.count('<legend class="pg-label">') == 4
    assert 'class="pg-choice-label"' in html
    assert 'class="pg-field-help"' in html


@pytest.mark.parametrize("route", ["poll_create", "meeting_create", "meeting_proposal_create"])
def test_task_creation_has_bounded_form_and_secondary_cancel(client, user, book_club, route):
    """Creation pages share bounded forms and a wrapped primary action row."""
    client.force_login(user)
    response = client.get(reverse(route, args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    html = response.content.decode()
    assert 'class="pg-task-form"' in html
    assert 'class="pg-form-actions"' in html
    assert 'class="pg-btn pg-btn-ghost">Cancel</a>' in html
