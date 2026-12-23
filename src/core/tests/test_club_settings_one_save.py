"""Club settings: one Save on General, a shorter Voting & Polls, and a warning only on change."""

from html.parser import HTMLParser
from http import HTTPStatus
from io import BytesIO

import pytest
from actstream.models import Action
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from core.models import BYLAWS_MAX_LENGTH, BookClubConfiguration


def _config_url(book_club) -> str:
    return reverse("book_club_config", kwargs={"book_club_id": book_club.id})


def _png(name: str = "club.png") -> SimpleUploadedFile:
    """Build a real PNG, since the picture field validates image content."""
    buffer = BytesIO()
    Image.new("RGB", (80, 80), color="red").save(buffer, format="PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


def _general(book_club, **fields: object) -> dict:
    """What the General form posts when nothing was touched, plus any changed fields."""
    return {"save_general": "1", "name": book_club.name, "bylaws": book_club.bylaws} | fields


def _verbs() -> list[str]:
    return list(Action.objects.order_by("timestamp").values_list("verb", flat=True))


def _messages(response) -> list[str]:
    return [str(message) for message in response.context["settings_messages"]]


class _ElementsById(HTMLParser):
    """Collect each element's attributes by id."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.by_id: dict[str, dict] = {}
        self.forms: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs) -> None:
        attributes = dict(attrs)
        element_id = attributes.get("id") or ""
        if tag == "form":
            self.forms.append(element_id)
        if element_id:
            self.by_id[element_id] = attributes


@pytest.fixture
def media(settings, tmp_path):
    """Keep uploaded pictures out of the real media folder."""
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


@pytest.mark.django_db
class TestGeneralOneSave:
    """Name, picture and bylaws share one form and one Save."""

    def test_general_tab_is_one_form_with_one_save(self, client, user, book_club):
        """Admins see one General form that carries the name, picture and bylaws fields."""
        client.force_login(user)
        html = client.get(_config_url(book_club)).content.decode()

        parsed = _ElementsById(html)
        assert "general-form" in parsed.forms
        assert not {"metadata-form", "picture-form"} & set(parsed.forms)
        general = html[html.index('id="general-form"') : html.index("</form>", html.index('id="general-form"'))]
        assert parsed.by_id["general-form"]["enctype"] == "multipart/form-data"
        assert 'name="save_general"' in general
        assert 'name="name"' in general
        assert 'name="club_picture"' in general
        assert 'name="bylaws"' in general
        assert general.count('type="submit"') == 1
        # The Overview link to the bylaws still lands on them
        assert 'id="bylaws-form"' in general

    def test_name_only(self, client, user, book_club):
        """Changing just the name renames the club and logs only that."""
        client.force_login(user)
        response = client.post(_config_url(book_club), _general(book_club, name="Night Readers"), follow=True)

        book_club.refresh_from_db()
        assert book_club.name == "Night Readers"
        assert not book_club.club_picture
        assert _messages(response) == ['Book club renamed to "Night Readers"!']
        assert _verbs() == ['renamed book club "Night Readers" from "Test Book Club"']

    def test_picture_only(self, client, user, book_club, media):
        """Choosing a picture saves it and leaves the name and bylaws alone."""
        client.force_login(user)
        response = client.post(_config_url(book_club), _general(book_club, club_picture=_png()), follow=True)

        book_club.refresh_from_db()
        assert book_club.club_picture
        assert book_club.name == "Test Book Club"
        assert _messages(response) == ["Book club picture updated successfully!"]
        assert _verbs() == []

    def test_remove_picture(self, client, user, book_club, media):
        """Ticking remove takes the picture off."""
        book_club.club_picture.save("old.png", _png("old.png"), save=True)
        client.force_login(user)
        response = client.post(_config_url(book_club), _general(book_club, remove_club_picture="on"), follow=True)

        book_club.refresh_from_db()
        assert not book_club.club_picture
        assert _messages(response) == ["Book club picture updated successfully!"]

    def test_bylaws_only(self, client, user, book_club):
        """Changing just the bylaws saves them and logs the change for members."""
        client.force_login(user)
        response = client.post(_config_url(book_club), _general(book_club, bylaws="No spoilers."), follow=True)

        book_club.refresh_from_db()
        assert book_club.bylaws == "No spoilers."
        assert book_club.name == "Test Book Club"
        assert _messages(response) == ["Bylaws updated!"]
        assert _verbs() == ["added club bylaws"]

    def test_all_three(self, client, user, book_club, media):
        """One Save changes all three and keeps each one's message and activity entry."""
        client.force_login(user)
        response = client.post(
            _config_url(book_club),
            _general(book_club, name="Night Readers", club_picture=_png(), bylaws="Bring snacks."),
            follow=True,
        )

        book_club.refresh_from_db()
        assert book_club.name == "Night Readers"
        assert book_club.club_picture
        assert book_club.bylaws == "Bring snacks."
        assert _messages(response) == [
            'Book club renamed to "Night Readers"!',
            "Book club picture updated successfully!",
            "Bylaws updated!",
        ]
        assert _verbs() == ['renamed book club "Night Readers" from "Test Book Club"', "added club bylaws"]

    @pytest.mark.parametrize("datastar", [False, True])
    def test_nothing_changed(self, client, user, book_club, datastar):
        """Saving with nothing changed says so and logs nothing."""
        book_club.bylaws = "Be kind"
        book_club.save()
        client.force_login(user)
        response = client.post(
            _config_url(book_club),
            _general(book_club, remove_club_picture="on"),
            headers={"Datastar-Request": "true"} if datastar else {},
        )
        if not datastar:
            assert response.status_code == HTTPStatus.FOUND
            response = client.get(_config_url(book_club))

        assert _messages(response) == ["No changes to save."]
        assert _verbs() == []

    def test_invalid_name_saves_nothing(self, client, user, book_club):
        """An empty name shows its error on the name field and the bylaws change waits."""
        client.force_login(user)
        response = client.post(_config_url(book_club), _general(book_club, name="", bylaws="New rules"))

        assert response.status_code == HTTPStatus.OK
        assert response.context["metadata_form"].errors["name"]
        assert not response.context["bylaws_form"].errors
        assert _messages(response) == []
        # The typed bylaws stay in the box so nothing is lost
        assert "New rules</textarea>" in response.content.decode()
        book_club.refresh_from_db()
        assert book_club.name == "Test Book Club"
        assert book_club.bylaws == ""
        assert _verbs() == []

    def test_invalid_picture_shows_on_picture_field(self, client, user, book_club, media):
        """A file that isn't an image errors on the picture field and saves nothing."""
        client.force_login(user)
        not_an_image = SimpleUploadedFile("notes.png", b"not an image", content_type="image/png")
        response = client.post(
            _config_url(book_club), _general(book_club, name="Night Readers", club_picture=not_an_image)
        )

        assert response.status_code == HTTPStatus.OK
        assert response.context["picture_form"].errors["club_picture"]
        assert not response.context["metadata_form"].errors
        book_club.refresh_from_db()
        assert book_club.name == "Test Book Club"
        assert not book_club.club_picture

    def test_too_long_bylaws_show_on_bylaws_field(self, client, user, book_club):
        """Bylaws over the limit error on the bylaws field and the rename waits."""
        client.force_login(user)
        response = client.post(
            _config_url(book_club),
            _general(book_club, name="Night Readers", bylaws="x" * (BYLAWS_MAX_LENGTH + 1)),
        )

        assert response.context["bylaws_form"].errors["bylaws"]
        book_club.refresh_from_db()
        assert book_club.name == "Test Book Club"

    def test_old_separate_saves_are_gone(self, client, user, book_club):
        """The three old per-section posts no longer change anything."""
        client.force_login(user)
        client.post(_config_url(book_club), {"save_metadata": "1", "name": "Renamed"})
        client.post(_config_url(book_club), {"save_bylaws": "1", "bylaws": "Rules"})

        book_club.refresh_from_db()
        assert book_club.name == "Test Book Club"
        assert book_club.bylaws == ""


@pytest.mark.django_db
class TestShorterVotingPolls:
    """Voting & Polls uses dropdowns, with numbers only under the rule that needs them."""

    def test_rules_are_dropdowns_not_radios(self, client, user, book_club):
        """The three rules render as selects; the tab has no radio buttons left."""
        client.force_login(user)
        html = client.get(_config_url(book_club)).content.decode()
        voting = html[
            html.index('id="voting-polls-form"') : html.index("</form>", html.index('id="voting-polls-form"'))
        ]

        for name in ("voting_permission_type", "poll_suggestor_type", "suggestor_permission_type"):
            assert f'<select name="{name}"' in voting
        assert 'type="radio"' not in voting
        assert "Who can vote" in voting
        assert "Who can suggest books" in voting
        assert '<details id="voting-more-options"' in voting
        more = voting[voting.index('id="voting-more-options"') :]
        assert 'name="restrict_voting_bad_standing"' in more
        assert 'name="restrict_suggesting_bad_standing"' in more

    def test_only_the_picked_rule_line_shows(self, client, user, book_club):
        """The line under a dropdown matches the saved pick; the others start hidden."""
        client.force_login(user)
        html = client.get(_config_url(book_club)).content.decode()

        free_line = html.index("Everyone in the club can vote in book polls.")
        rated_line = html.index("Members can vote once they've rated the current book.")
        assert 'style="display: none"' not in html[html.rindex("<p", 0, free_line) : free_line]
        assert 'style="display: none"' in html[html.rindex("<p", 0, rated_line) : rated_line]

    def test_numbers_hidden_until_a_rule_needs_them(self, client, user, book_club):
        """X/Y inputs start hidden for free voting and show for a saved X-of-Y rule."""
        client.force_login(user)
        url = _config_url(book_club)
        html = client.get(url).content.decode()
        x_input = html.index('name="voting_permission_x"')
        wrapper = html[html.rindex("data-show=", 0, x_input) : x_input]
        assert "read_x_of_y" in wrapper
        assert 'style="display: none"' in wrapper

        config = book_club.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.READ_X_OF_Y
        config.voting_permission_x = 2
        config.voting_permission_y = 3
        config.save()
        html = client.get(url).content.decode()
        x_input = html.index('name="voting_permission_x"')
        assert 'style="display: none"' not in html[html.rindex("data-show=", 0, x_input) : x_input]

    def test_round_trip_saves_the_same_settings(self, client, user, book_club):
        """Posting the tab saves every setting exactly as before the redesign."""
        client.force_login(user)
        response = client.post(
            _config_url(book_club),
            {
                "save_voting_polls": "1",
                "voting_permission_type": "current_and_x_of_y",
                "voting_permission_x": "2",
                "voting_permission_y": "4",
                "poll_suggestor_type": "pick_x",
                "poll_suggestor_x": "3",
                "suggestor_permission_type": "read_x_of_y",
                "suggestor_permission_x": "1",
                "suggestor_permission_y": "2",
                "allow_suggestion_notes": "on",
                "restrict_voting_bad_standing": "on",
            },
            follow=True,
        )

        assert _messages(response) == ["Voting and polls configuration updated successfully!"]
        config = BookClubConfiguration.objects.get(book_club=book_club)
        assert (config.voting_permission_type, config.voting_permission_x, config.voting_permission_y) == (
            "current_and_x_of_y",
            2,
            4,
        )
        assert (config.poll_suggestor_type, config.poll_suggestor_x) == ("pick_x", 3)
        assert (config.suggestor_permission_type, config.suggestor_permission_x, config.suggestor_permission_y) == (
            "read_x_of_y",
            1,
            2,
        )
        assert config.allow_suggestion_notes
        assert config.restrict_voting_bad_standing
        assert not config.restrict_suggesting_bad_standing

        # The saved picks come back selected, and the More options summary says a limit is on
        html = client.get(_config_url(book_club)).content.decode()
        assert '<option value="current_and_x_of_y" selected>' in html
        assert '<option value="pick_x" selected>' in html
        assert 'name="voting_permission_x" value="2"' in html
        assert "Bad-standing limits on" in html

    def test_numbers_cleared_when_rule_does_not_need_them(self, client, user, book_club):
        """Picking a rule without numbers still clears the old X/Y, as before."""
        config = book_club.get_configuration()
        config.voting_permission_type = BookClubConfiguration.VotingPermissionType.READ_X_OF_Y
        config.voting_permission_x = 2
        config.voting_permission_y = 3
        config.save()
        client.force_login(user)
        client.post(
            _config_url(book_club),
            {
                "save_voting_polls": "1",
                "voting_permission_type": "free",
                "voting_permission_x": "2",
                "voting_permission_y": "3",
                "poll_suggestor_type": "admin_controlled",
                "suggestor_permission_type": "free",
            },
        )

        config.refresh_from_db()
        assert config.voting_permission_type == "free"
        assert config.voting_permission_x is None
        assert config.voting_permission_y is None

    def test_missing_numbers_still_rejected(self, client, user, book_club):
        """An X-of-Y rule without numbers shows the same error and saves nothing."""
        client.force_login(user)
        response = client.post(
            _config_url(book_club),
            {
                "save_voting_polls": "1",
                "voting_permission_type": "read_x_of_y",
                "poll_suggestor_type": "admin_controlled",
                "suggestor_permission_type": "free",
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert "Both X and Y values are required for this voting permission type." in response.content.decode()
        assert BookClubConfiguration.objects.get(book_club=book_club).voting_permission_type == "free"


@pytest.mark.django_db
class TestRatingScaleWarning:
    """The rating-scale warning appears only once an admin picks a different scale."""

    def test_warning_hidden_by_default(self, client, user, book_club):
        """On load the saved scale is picked, so the warning starts hidden."""
        client.force_login(user)
        html = client.get(_config_url(book_club)).content.decode()

        warning = _ElementsById(html).by_id["rating-scale-warning"]
        assert warning.get("style") == "display: none"
        assert warning["data-show"] == "$ratingScaleType !== 'five_star'"

    def test_warning_compares_against_saved_scale(self, client, user, book_club):
        """After switching to ten-point, the warning shows when picking anything but ten-point."""
        config = book_club.get_configuration()
        config.rating_scale_type = BookClubConfiguration.RatingScaleType.TEN_POINT
        config.save()
        client.force_login(user)
        html = client.get(_config_url(book_club)).content.decode()

        warning = _ElementsById(html).by_id["rating-scale-warning"]
        assert warning.get("style") == "display: none"
        assert warning["data-show"] == "$ratingScaleType !== 'ten_point'"

    def test_members_never_see_the_warning(self, client, other_user, book_club, other_membership):
        """The read-only Preferences tab has no warning at all."""
        client.force_login(other_user)
        html = client.get(_config_url(book_club)).content.decode()

        assert "rating-scale-warning" not in html
