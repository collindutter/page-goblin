"""Members see "How this club works" instead of a read-only Settings page (issue #667)."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import BookClubConfiguration

Config = BookClubConfiguration


def _rules(**fields: object) -> list[str]:
    return Config(**fields).member_rules()


class TestMemberRules:
    """The card's sentences, built from the club's configuration."""

    def test_defaults_show_only_the_three_basics(self):
        """A club on the defaults gets voting, who adds books and the scale, and nothing switched off."""
        assert _rules() == [
            "Every member can vote in book polls.",
            "Admins and managers add the books to each poll.",
            "Books are rated from 0.5 to 5 stars.",
        ]

    @pytest.mark.parametrize(
        ("voting", "x", "y", "expected"),
        [
            (Config.VotingPermissionType.FREE, None, None, "Every member can vote in book polls."),
            (
                Config.VotingPermissionType.READ_LAST_BOOK,
                None,
                None,
                "To vote in a book poll, rate the current book (or promise to finish it) first.",
            ),
            (
                Config.VotingPermissionType.READ_X_OF_Y,
                2,
                3,
                "To vote in a book poll, you need ratings on 2 of the last 3 books.",
            ),
            (
                Config.VotingPermissionType.CURRENT_AND_X_OF_Y,
                3,
                4,
                (
                    "To vote in a book poll, rate the current book (or promise to finish it) and 3 of the last 4 books,"
                    " counting the current one."
                ),
            ),
            # Missing X or Y lets everyone vote (see BookClub.can_user_vote), so the card says so
            (Config.VotingPermissionType.READ_X_OF_Y, None, 3, "Every member can vote in book polls."),
        ],
    )
    def test_voting_rule(self, voting, x, y, expected):
        """Each voting type reads as one sentence; only the current book can be promised."""
        assert _rules(voting_permission_type=voting, voting_permission_x=x, voting_permission_y=y)[0] == expected

    @pytest.mark.parametrize(
        ("suggester", "x", "expected"),
        [
            (Config.PollSuggesterType.ADMIN_CONTROLLED, None, "Admins and managers add the books to each poll."),
            (Config.PollSuggesterType.ONE_PER_MEMBER, None, "Each member can suggest one book for each poll."),
            (Config.PollSuggesterType.PICK_X, 3, "For each poll, admins pick 3 members to suggest books."),
            (Config.PollSuggesterType.PICK_X, 1, "For each poll, admins pick 1 member to suggest books."),
            (Config.PollSuggesterType.PICK_X, None, "For each poll, admins pick members to suggest books."),
        ],
    )
    def test_who_adds_books(self, suggester, x, expected):
        """How polls get their options is the second line."""
        assert _rules(poll_suggestor_type=suggester, poll_suggestor_x=x)[1] == expected

    @pytest.mark.parametrize(
        ("permission", "x", "y", "expected"),
        [
            (
                Config.SuggesterPermissionType.READ_LAST_BOOK,
                None,
                None,
                "To suggest a book, rate the current book first.",
            ),
            (
                Config.SuggesterPermissionType.READ_X_OF_Y,
                1,
                2,
                "To suggest a book, you need ratings on 1 of the last 2 books.",
            ),
            (
                Config.SuggesterPermissionType.CURRENT_AND_X_OF_Y,
                2,
                5,
                "To suggest a book, rate the current book and 2 of the last 5 books, counting the current one.",
            ),
        ],
    )
    def test_suggesting_requirement(self, permission, x, y, expected):
        """When members suggest, their reading requirement follows; a promise doesn't count here."""
        rules = _rules(
            poll_suggestor_type=Config.PollSuggesterType.ONE_PER_MEMBER,
            suggestor_permission_type=permission,
            suggestor_permission_x=x,
            suggestor_permission_y=y,
        )
        assert rules[2] == expected

    def test_suggesting_requirement_hidden_when_admins_add_books(self):
        """Members don't suggest in an admin-run club, so their reading requirement doesn't apply."""
        rules = _rules(suggestor_permission_type=Config.SuggesterPermissionType.READ_LAST_BOOK)
        assert not any("suggest" in rule for rule in rules)

    def test_rotation_line_only_when_on(self):
        """Rotation says what it means, and only when the club uses it."""
        assert not any("take turns" in rule for rule in _rules())
        assert "Members take turns: once your book is picked, you sit out until everyone has had a turn." in _rules(
            rotation_enabled=True
        )

    @pytest.mark.parametrize(
        ("voting", "suggesting", "suggester", "expected"),
        [
            (
                True,
                True,
                Config.PollSuggesterType.ONE_PER_MEMBER,
                "Members in bad standing can't vote or suggest books.",
            ),
            (True, False, Config.PollSuggesterType.ONE_PER_MEMBER, "Members in bad standing can't vote."),
            (False, True, Config.PollSuggesterType.PICK_X, "Members in bad standing can't suggest books."),
            (True, True, Config.PollSuggesterType.ADMIN_CONTROLLED, "Members in bad standing can't vote."),
        ],
    )
    def test_bad_standing_limits(self, voting, suggesting, suggester, expected):
        """Bad standing limits show only when on, naming just what they block."""
        rules = _rules(
            restrict_voting_bad_standing=voting,
            restrict_suggesting_bad_standing=suggesting,
            poll_suggestor_type=suggester,
            poll_suggestor_x=2,
        )
        assert expected in rules

    def test_no_bad_standing_line_when_off(self):
        """Nothing about bad standing when it blocks nothing members do."""
        assert not any("bad standing" in rule for rule in _rules())
        assert not any("bad standing" in rule for rule in _rules(restrict_suggesting_bad_standing=True))

    def test_rating_scale(self):
        """The scale is always the last line."""
        assert _rules()[-1] == "Books are rated from 0.5 to 5 stars."
        assert _rules(rating_scale_type=Config.RatingScaleType.TEN_POINT)[-1] == "Books are rated from 0 to 10."


def _detail_html(client, book_club) -> str:
    return client.get(reverse("book_club_detail", args=[book_club.id])).content.decode()


def _card(html: str) -> str:
    start = html.index('id="how-this-club-works"')
    return html[start : html.index("</section>", start)]


@pytest.mark.django_db
class TestOverviewCard:
    """Everyone sees the card at the bottom of the Overview tab."""

    def test_member_sees_rules(self, client, other_user, book_club, other_membership):
        """The card lists the club's rules, worded from its settings."""
        config = book_club.get_configuration()
        config.voting_permission_type = Config.VotingPermissionType.READ_LAST_BOOK
        config.rotation_enabled = True
        config.save()
        client.force_login(other_user)
        card = _card(_detail_html(client, book_club))
        assert "How this club works" in card
        assert "To vote in a book poll, rate the current book (or promise to finish it) first." in card
        assert "Members take turns" in card
        assert "bad standing" not in card
        assert "Write bylaws" not in card

    def test_card_is_last_on_overview(self, client, other_user, book_club, other_membership, book):
        """It replaces the bylaws section below Recent Activity."""
        # A club with a book shows Recent Activity; a brand-new club shows the welcome card instead.
        book_club.current_book = book
        book_club.save(update_fields=["current_book"])
        client.force_login(other_user)
        html = _detail_html(client, book_club)
        assert html.index("Recent Activity") < html.index('id="how-this-club-works"')

    def test_admin_gets_bylaws_button_when_none(self, client, user, book_club):
        """Admins get a compact button to write bylaws; it goes once there are some."""
        client.force_login(user)
        card = _card(_detail_html(client, book_club))
        config_url = reverse("book_club_config", args=[book_club.id])
        assert f'href="{config_url}#bylaws-form"' in card
        assert "pg-btn" in card

        book_club.bylaws = "No spoilers."
        book_club.save()
        card = _card(_detail_html(client, book_club))
        assert "#bylaws-form" not in card
        assert "No spoilers." in card


@pytest.mark.django_db
class TestHeaderSettingsButton:
    """The header's Settings button is for admins and managers only."""

    @pytest.mark.parametrize(("role", "shown"), [("member", False), ("manager", True), ("admin", True)])
    def test_settings_button_by_role(self, client, user, other_user, book_club, other_membership, role, shown):
        """Plain members have nothing to change there, so they don't get the button."""
        if role == "manager":
            other_membership.make_manager(changed_by_user=user)
        elif role == "admin":
            other_membership.make_admin(changed_by_user=user)
        client.force_login(other_user)
        assert ('aria-label="Club settings"' in _detail_html(client, book_club)) is shown


@pytest.mark.django_db
class TestSettingsPage:
    """Members are sent to the card; managers still get Settings; admins keep everything."""

    def test_member_redirected_to_card(self, client, other_user, book_club, other_membership):
        """An old Settings link lands on the card."""
        client.force_login(other_user)
        response = client.get(reverse("book_club_config", args=[book_club.id]))
        assert response.status_code == HTTPStatus.FOUND
        assert response.url == reverse("book_club_detail", args=[book_club.id]) + "#how-this-club-works"

    def test_member_still_cannot_post(self, client, other_user, book_club, other_membership):
        """The redirect doesn't open the settings to members."""
        client.force_login(other_user)
        client.post(reverse("book_club_config", args=[book_club.id]), {"save_metadata": "1", "name": "Nope"})
        book_club.refresh_from_db()
        assert book_club.name == "Test Book Club"

    def test_manager_sees_card_not_preferences(self, client, user, other_user, book_club, other_membership):
        """Managers get the card in place of the old read-only fields; the card covers the scale."""
        other_membership.make_manager(changed_by_user=user)
        client.force_login(other_user)
        response = client.get(reverse("book_club_config", args=[book_club.id]))
        assert response.status_code == HTTPStatus.OK
        html = response.content.decode()
        assert 'id="how-this-club-works"' in html
        assert 'aria-label="Preferences"' not in html
        assert "Danger Zone" not in html
        assert "Leave Book Club" not in html

    def test_admin_keeps_preferences(self, client, user, book_club):
        """Admins still edit everything, and don't get the card there."""
        client.force_login(user)
        html = client.get(reverse("book_club_config", args=[book_club.id])).content.decode()
        assert 'aria-label="Preferences"' in html
        assert 'id="preferences-form"' in html
        assert 'id="how-this-club-works"' not in html


@pytest.mark.django_db
class TestLeaveButton:
    """Leave club sits at the bottom of the Members tab for everyone but admins."""

    @pytest.mark.parametrize(("role", "shown"), [("member", True), ("manager", True), ("admin", False)])
    def test_leave_button_by_role(self, client, user, other_user, book_club, other_membership, role, shown):
        """Same confirm and endpoint as before, as a compact outline button."""
        if role == "manager":
            other_membership.make_manager(changed_by_user=user)
        elif role == "admin":
            other_membership.make_admin(changed_by_user=user)
        client.force_login(other_user)
        html = _detail_html(client, book_club)
        assert ('id="leave-club"' in html) is shown
        if shown:
            assert reverse("leave_book_club", args=[book_club.id]) in html
            assert "Are you sure you want to leave" in html
            assert html.index('id="leave-club"') > html.index('id="club-tab-members"')
