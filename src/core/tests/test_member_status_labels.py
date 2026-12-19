"""The Members tab shows status labels only for exceptions."""

from http import HTTPStatus

import pytest
from django.urls import reverse

from core.models import BookClubMembership


def _members_html(client, viewer, book_club) -> str:
    client.force_login(viewer)
    response = client.get(reverse("book_club_detail", args=[book_club.id]))
    assert response.status_code == HTTPStatus.OK
    return response.content.decode()


@pytest.mark.django_db
def test_everyone_normal_shows_no_labels(client, user, book_club, other_membership, rotation):
    """With everyone in good standing and in rotation, no row gets a label."""
    assert rotation is not None
    html = _members_html(client, user, book_club)
    assert "Good Standing</span>" not in html
    assert "In Rotation</span>" not in html
    assert "Bad Standing</span>" not in html
    assert "Out of Rotation</span>" not in html


@pytest.mark.django_db
def test_admin_sees_bad_standing_and_out_of_rotation(client, user, book_club, other_membership, rotation):
    """Admins see the exceptions on the member's row."""
    other_membership.set_status(BookClubMembership.Status.BAD, changed_by_user=user)
    rotation.remove_member(other_membership, removed_by=user)
    html = _members_html(client, user, book_club)
    assert html.count("Bad Standing</span>") == 1
    assert html.count("Out of Rotation</span>") == 1
    assert "Good Standing</span>" not in html
    assert "In Rotation</span>" not in html


@pytest.mark.django_db
def test_member_sees_out_of_rotation_but_not_standing(client, user, other_user, book_club, other_membership, rotation):
    """Plain members see who is out of rotation, but standing stays admin-only as before."""
    membership = BookClubMembership.objects.get(user=user, book_club=book_club)
    other_membership.set_status(BookClubMembership.Status.BAD, changed_by_user=user)
    rotation.remove_member(membership, removed_by=user)
    html = _members_html(client, other_user, book_club)
    assert html.count("Out of Rotation</span>") == 1
    assert "Bad Standing</span>" not in html
    assert "In Rotation</span>" not in html


@pytest.mark.django_db
def test_no_rotation_labels_when_rotation_is_off(client, user, book_club, other_membership):
    """Clubs without rotation show no rotation labels at all."""
    html = _members_html(client, user, book_club)
    assert "Out of Rotation</span>" not in html
    assert "In Rotation</span>" not in html
