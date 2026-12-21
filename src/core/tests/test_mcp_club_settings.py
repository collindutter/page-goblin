"""Club settings, bylaws included, through the MCP tools, end to end with a real client."""

from __future__ import annotations

import pytest
from actstream.models import Action
from asgiref.sync import sync_to_async
from mcp import Client
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from pydantic import ValidationError

from core.club_settings_commands import ClubSettingsCommand
from core.mcp_server import create_server
from core.models import BookClub, BookClubConfiguration, ManagementAction

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


def _token(user, book_club, scopes=("club:read", "club:write")) -> AccessToken:
    return AccessToken(
        token="test-access-token",
        subject=str(user.pk),
        client_id="test-client",
        scopes=list(scopes),
        claims={"book_club_id": str(book_club.pk)},
    )


@pytest.fixture
def writes(settings):
    """Enable MCP writes for this test."""
    settings.MCP_WRITES_ENABLED = True


@pytest.fixture
def as_admin(user, book_club):
    """A server acting as the club admin `user`."""
    with auth_context_var.set(AuthenticatedUser(_token(user, book_club))):
        yield create_server()


@pytest.fixture
def as_member(other_user, other_membership, book_club):
    """A server acting as the ordinary member `other_user`."""
    with auth_context_var.set(AuthenticatedUser(_token(other_user, book_club))):
        yield create_server()


def _change(key: str = "settings-1", **settings: object) -> dict[str, object]:
    return {"command": settings, "request_key": key}


async def _config(book_club) -> BookClubConfiguration:
    return await sync_to_async(lambda: BookClubConfiguration.objects.get(book_club=book_club))()


async def test_admin_changes_bylaws_and_reads_them_back(as_admin, book_club, user, writes):
    """An admin replaces the bylaws; the club context shows the new text and members see it in the feed."""
    async with Client(as_admin) as client:
        result = await client.call_tool("manage_club_settings", _change(bylaws="  No spoilers.\r\nBring snacks.  "))
        assert not result.is_error, result.content
        assert result.structured_content["changed"] == ["bylaws"]
        context = await client.call_tool("get_club_context")
    assert context.structured_content["bylaws"] == "No spoilers.\nBring snacks."
    assert context.structured_content["can_change_settings"] is True
    await book_club.arefresh_from_db()
    assert book_club.bylaws == "No spoilers.\nBring snacks."
    assert await Action.objects.filter(verb="added club bylaws").aexists()


async def test_only_given_settings_change(as_admin, book_club, writes):
    """Changing one setting keeps every other setting as it was."""
    config = await _config(book_club)
    config.show_ratings_before_closed = True
    config.allow_suggestion_notes = True
    await config.asave()
    async with Client(as_admin) as client:
        result = await client.call_tool("manage_club_settings", _change(rating_scale_type="ten_point"))
        assert not result.is_error, result.content
    config = await _config(book_club)
    assert config.rating_scale_type == BookClubConfiguration.RatingScaleType.TEN_POINT
    assert config.show_ratings_before_closed is True
    assert config.allow_suggestion_notes is True
    assert result.structured_content["changed"] == ["rating_scale_type"]
    assert result.structured_content["settings"]["rating_scale_type"] == "ten_point"


async def test_same_rules_as_settings_page(as_admin, book_club, writes):
    """X can't be more than Y, and a refused change saves nothing, not even the valid parts."""
    async with Client(as_admin) as client:
        result = await client.call_tool(
            "manage_club_settings",
            _change(
                bylaws="New rules",
                voting_permission_type="read_x_of_y",
                voting_permission_x=5,
                voting_permission_y=2,
            ),
        )
    assert result.is_error
    assert "cannot be greater" in str(result.content)
    await book_club.arefresh_from_db()
    assert book_club.bylaws == ""
    assert (await _config(book_club)).voting_permission_type == BookClubConfiguration.VotingPermissionType.FREE
    assert not await ManagementAction.objects.aexists()


async def test_x_and_y_clear_for_types_that_dont_use_them(as_admin, book_club, writes):
    """Like the settings page, counts only stay with the permission types that use them."""
    async with Client(as_admin) as client:
        first = await client.call_tool(
            "manage_club_settings",
            _change(voting_permission_type="read_x_of_y", voting_permission_x=2, voting_permission_y=3),
        )
        assert not first.is_error, first.content
        second = await client.call_tool("manage_club_settings", _change(key="k2", voting_permission_type="free"))
        assert not second.is_error, second.content
    config = await _config(book_club)
    assert (config.voting_permission_x, config.voting_permission_y) == (None, None)


async def test_turning_rotation_on_starts_one(as_admin, book_club, writes):
    """Enabling rotation does what the settings page does: it starts a rotation."""
    async with Client(as_admin) as client:
        result = await client.call_tool("manage_club_settings", _change(rotation_enabled=True))
        assert not result.is_error, result.content
    assert (await _config(book_club)).rotation_enabled is True
    assert await sync_to_async(book_club.get_active_rotation)() is not None


async def test_rename(as_admin, book_club, writes):
    """An admin can rename the club."""
    async with Client(as_admin) as client:
        result = await client.call_tool("manage_club_settings", _change(name="Night Readers"))
        assert not result.is_error, result.content
    await book_club.arefresh_from_db()
    assert book_club.name == "Night Readers"


async def test_members_who_arent_admins_cant_change_settings(as_member, book_club, writes):
    """Only admins change settings, as on the settings page."""
    async with Client(as_member) as client:
        context = await client.call_tool("get_club_context")
        assert context.structured_content["can_change_settings"] is False
        result = await client.call_tool("manage_club_settings", _change(bylaws="Members rule"))
    assert result.is_error
    await book_club.arefresh_from_db()
    assert book_club.bylaws == ""


async def test_retry_replays_and_a_reused_key_needs_the_same_change(as_admin, book_club, writes):
    """Retrying with the same key returns the first result; a different change needs a fresh key."""
    async with Client(as_admin) as client:
        first = await client.call_tool("manage_club_settings", _change(bylaws="One"))
        again = await client.call_tool("manage_club_settings", _change(bylaws="One"))
        different = await client.call_tool("manage_club_settings", _change(bylaws="Two"))
    assert first.structured_content == again.structured_content
    assert different.is_error
    assert await ManagementAction.objects.filter(kind="settings").acount() == 1


async def test_writes_need_switch_and_scope(user, book_club, settings):
    """Writes respect the MCP write switch, and the read-only scope can't write."""
    settings.MCP_WRITES_ENABLED = False
    with auth_context_var.set(AuthenticatedUser(_token(user, book_club))):
        async with Client(create_server()) as client:
            result = await client.call_tool("manage_club_settings", _change(bylaws="Nope"))
            assert result.is_error
            assert "disabled" in str(result.content)
    settings.MCP_WRITES_ENABLED = True
    with auth_context_var.set(AuthenticatedUser(_token(user, book_club, scopes=("club:read",)))):
        async with Client(create_server()) as client:
            result = await client.call_tool("manage_club_settings", _change(bylaws="Nope"))
            assert result.is_error
            assert "scope" in str(result.content).lower()
    assert await BookClub.objects.filter(pk=book_club.pk, bylaws="").aexists()


@pytest.mark.filterwarnings("ignore")
async def test_command_needs_a_setting_and_refuses_unknown_ones():
    """A change names at least one known setting."""
    with pytest.raises(ValidationError):
        ClubSettingsCommand.model_validate({})
    with pytest.raises(ValidationError):
        ClubSettingsCommand.model_validate({"picture": "x"})
    with pytest.raises(ValidationError):
        ClubSettingsCommand.model_validate({"rating_scale_type": "stars"})
