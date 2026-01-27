"""Book club router for book club endpoints."""

from uuid import UUID

from django.http import HttpRequest
from ninja import Router
from ninja.errors import HttpError

from api.permissions import require_membership
from api.schemas.book_clubs import (
    BookClubCreate,
    BookClubJoin,
    BookClubListOut,
    BookClubOut,
    MembershipOut,
)
from core.models import BookClub, BookClubMembership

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
