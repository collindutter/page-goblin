"""User router for user profile endpoints."""

from django.http import HttpRequest
from ninja import Router

from api.schemas.users import UserOut

router = Router(tags=["users"])


@router.get("/me/", response=UserOut)
def get_current_user(request: HttpRequest) -> UserOut:
    """Get the current authenticated user's profile.

    Returns:
        UserOut: The current user's profile information.
    """
    user = request.auth
    return UserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        goodreads_url=user.goodreads_url,
        profile_picture_url=user.get_profile_picture_url(),
    )
