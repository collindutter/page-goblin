"""Book club router for book club endpoints."""

from django.http import HttpRequest
from ninja import Router

from api.schemas.book_clubs import BookClubCreate, BookClubListOut, BookClubOut
from core.models import BookClub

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
