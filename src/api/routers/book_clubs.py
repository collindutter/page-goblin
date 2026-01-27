"""Book club router for book club endpoints."""

from uuid import UUID

from django.http import HttpRequest
from ninja import Router
from ninja.errors import HttpError

from api.permissions import require_admin, require_membership
from api.schemas.book_clubs import (
    BookClubCreate,
    BookClubJoin,
    BookClubListOut,
    BookClubOut,
    BookClubUpdate,
    MembershipOut,
)
from core.models import BookClub, BookClubMembership
from core.permissions import revoke_all_permissions

router = Router(tags=["book-clubs"])


@router.get("/", response=list[BookClubListOut])
def list_book_clubs(request: HttpRequest) -> list[BookClubListOut]:
    """List all book clubs the current user is a member of.

    Returns:
        list[BookClubListOut]: List of book clubs.
    """
    user = request.auth
    clubs = BookClub.objects.filter(members=user).prefetch_related("members")

    return [
        BookClubListOut(
            id=club.id,
            name=club.name,
            shortcode=club.shortcode,
            club_picture_url=club.club_picture.url if club.club_picture else None,
            member_count=club.members.count(),
        )
        for club in clubs
    ]


@router.post("/", response={201: BookClubOut})
def create_book_club(request: HttpRequest, payload: BookClubCreate) -> tuple[int, BookClubOut]:
    """Create a new book club.

    The authenticated user becomes the admin of the new club.

    Returns:
        BookClubOut: The created book club.
    """
    user = request.auth

    # Generate unique shortcode
    shortcode = BookClub.generate_unique_shortcode()

    # Create the book club
    club = BookClub.objects.create(
        name=payload.name,
        shortcode=shortcode,
    )

    # Add the creator as admin
    club.add_member(user, added_by_user=user, as_admin=True)

    return 201, BookClubOut(
        id=club.id,
        name=club.name,
        shortcode=club.shortcode,
        club_picture_url=club.club_picture.url if club.club_picture else None,
        current_book_id=club.current_book_id,
        created_at=club.created_at,
    )


@router.post("/join/", response=BookClubOut)
def join_book_club(request: HttpRequest, payload: BookClubJoin) -> BookClubOut:
    """Join a book club using its shortcode.

    Returns:
        BookClubOut: The joined book club.

    Raises:
        404: Book club not found.
        400: Already a member.
    """
    user = request.auth
    club = BookClub.objects.filter(shortcode=payload.shortcode.upper()).first()

    if not club:
        raise HttpError(404, "Book club not found")

    if club.is_member(user):
        raise HttpError(400, "You are already a member of this book club")

    club.add_member(user, added_by_user=user, as_admin=False)

    return BookClubOut(
        id=club.id,
        name=club.name,
        shortcode=club.shortcode,
        club_picture_url=club.club_picture.url if club.club_picture else None,
        current_book_id=club.current_book_id,
        created_at=club.created_at,
    )


@router.get("/{book_club_id}/", response=BookClubOut)
@require_membership
def get_book_club(request: HttpRequest, book_club_id: UUID) -> BookClubOut:  # noqa: ARG001
    """Get book club details.

    Requires membership in the book club.

    Returns:
        BookClubOut: The book club details.
    """
    club = request.book_club  # type: ignore[attr-defined]
    return BookClubOut(
        id=club.id,
        name=club.name,
        shortcode=club.shortcode,
        club_picture_url=club.club_picture.url if club.club_picture else None,
        current_book_id=club.current_book_id,
        created_at=club.created_at,
    )


@router.get("/{book_club_id}/members/", response=list[MembershipOut])
@require_membership
def list_book_club_members(request: HttpRequest, book_club_id: UUID) -> list[MembershipOut]:  # noqa: ARG001
    """List all members of a book club.

    Requires membership in the book club.

    Returns:
        list[MembershipOut]: List of memberships.
    """
    club = request.book_club  # type: ignore[attr-defined]
    memberships = BookClubMembership.objects.filter(book_club=club).select_related("user", "role")

    return [
        MembershipOut(
            user_id=m.user.id,
            username=m.user.username,
            first_name=m.user.first_name,
            last_name=m.user.last_name,
            role=m.role.role_type if m.role else "member",
            profile_picture_url=m.user.get_profile_picture_url(),
            joined_at=m.created_at,
        )
        for m in memberships
    ]


@router.patch("/{book_club_id}/", response=BookClubOut)
@require_admin
def update_book_club(request: HttpRequest, book_club_id: UUID, payload: BookClubUpdate) -> BookClubOut:  # noqa: ARG001
    """Update book club settings.

    Requires admin role in the book club.

    Returns:
        BookClubOut: The updated book club.
    """
    club = request.book_club  # type: ignore[attr-defined]

    if payload.name is not None:
        club.name = payload.name
        club.save(update_fields=["name", "updated_at"])

    return BookClubOut(
        id=club.id,
        name=club.name,
        shortcode=club.shortcode,
        club_picture_url=club.club_picture.url if club.club_picture else None,
        current_book_id=club.current_book_id,
        created_at=club.created_at,
    )


@router.delete("/{book_club_id}/", response={204: None})
@require_admin
def delete_book_club(request: HttpRequest, book_club_id: UUID) -> tuple[int, None]:  # noqa: ARG001
    """Delete a book club.

    Requires admin role in the book club.

    Returns:
        204: No content on success.
    """
    club = request.book_club  # type: ignore[attr-defined]
    club.delete()
    return 204, None


@router.post("/{book_club_id}/leave/", response={204: None})
@require_membership
def leave_book_club(request: HttpRequest, book_club_id: UUID) -> tuple[int, None]:  # noqa: ARG001
    """Leave a book club.

    Returns:
        204: No content on success.

    Raises:
        400: Cannot leave if you are the only admin.
    """
    club = request.book_club  # type: ignore[attr-defined]
    membership = request.membership  # type: ignore[attr-defined]

    # Check if user is the only admin
    if membership.is_admin:
        admin_count = BookClubMembership.objects.filter(
            book_club=club,
            role__role_type="admin",
        ).count()
        if admin_count == 1:
            raise HttpError(400, "Cannot leave: you are the only admin. Transfer admin role first.")

    # Remove permissions and delete membership
    revoke_all_permissions(membership)
    membership.delete()

    return 204, None


@router.delete("/{book_club_id}/members/{user_id}/", response={204: None})
@require_admin
def remove_member(request: HttpRequest, book_club_id: UUID, user_id: int) -> tuple[int, None]:  # noqa: ARG001
    """Remove a member from the book club.

    Requires admin role in the book club.

    Returns:
        204: No content on success.

    Raises:
        404: Member not found.
        400: Cannot remove yourself or another admin.
    """
    club = request.book_club  # type: ignore[attr-defined]
    user = request.auth

    # Cannot remove yourself via this endpoint
    if user.id == user_id:
        raise HttpError(400, "Cannot remove yourself. Use the leave endpoint instead.")

    membership = BookClubMembership.objects.filter(book_club=club, user_id=user_id).first()
    if not membership:
        raise HttpError(404, "Member not found")

    # Cannot remove another admin
    if membership.is_admin:
        raise HttpError(400, "Cannot remove another admin")

    # Remove permissions and delete membership
    revoke_all_permissions(membership)
    membership.delete()

    return 204, None
