"""Members tab labels: "In Rotation" for members in rotation, "Bad Standing" for admins, nothing else."""

from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import dateformat

from core.models import BookClubMembership


def _members_html(client, viewer, book_club) -> str:
    client.force_login(viewer)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    return response.content.decode()


@pytest.mark.django_db
def test_everyone_normal_shows_in_rotation_only(client, user, book_club, other_membership, rotation):
    """In good standing and in rotation: each row says In Rotation, and nobody says Good Standing."""
    assert rotation is not None
    html = _members_html(client, user, book_club)
    assert html.count("In Rotation</span>") == 2
    assert "Good Standing</span>" not in html
    assert "Bad Standing</span>" not in html
    assert "Out of Rotation" not in html


@pytest.mark.django_db
def test_admin_sees_bad_standing_and_no_label_when_out_of_rotation(client, user, book_club, other_membership, rotation):
    """Admins see Bad Standing; a member out of rotation simply has no rotation label."""
    other_membership.set_status(BookClubMembership.Status.BAD, changed_by_user=user)
    rotation.remove_member(other_membership, removed_by=user)
    html = _members_html(client, user, book_club)
    assert html.count("Bad Standing</span>") == 1
    assert html.count("In Rotation</span>") == 1
    assert "Out of Rotation" not in html
    assert "Good Standing</span>" not in html


@pytest.mark.django_db
def test_member_sees_in_rotation_but_not_standing(client, user, other_user, book_club, other_membership, rotation):
    """Plain members see who is in rotation, but standing stays admin-only as before."""
    membership = BookClubMembership.objects.get(user=user, book_club=book_club)
    other_membership.set_status(BookClubMembership.Status.BAD, changed_by_user=user)
    rotation.remove_member(membership, removed_by=user)
    html = _members_html(client, other_user, book_club)
    assert html.count("In Rotation</span>") == 1
    assert "Out of Rotation" not in html
    assert "Bad Standing</span>" not in html


@pytest.mark.django_db
def test_no_rotation_labels_when_rotation_is_off(client, user, book_club, other_membership):
    """Clubs without rotation show no rotation labels at all."""
    html = _members_html(client, user, book_club)
    assert "In Rotation</span>" not in html
    assert "Out of Rotation" not in html


@pytest.mark.django_db
def test_plain_members_see_no_join_dates(client, other_user, book_club, other_membership):
    """Member rows no longer show the date each person joined."""
    html = _members_html(client, other_user, book_club)
    joined = dateformat.format(other_membership.created_at, "M d, Y")
    assert f'<p class="text-sm opacity-70">{joined}</p>' not in html
