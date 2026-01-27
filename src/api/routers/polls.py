"""Poll router for poll endpoints."""

from uuid import UUID

from django.http import HttpRequest
from ninja import Router
from ninja.errors import HttpError

from api.permissions import require_membership
from api.schemas.polls import BookOut, PollDetailOut, PollOptionOut, PollOut
from core.models import BookClubPoll

router = Router(tags=["polls"])


@router.get("/{book_club_id}/polls/", response=list[PollOut])
@require_membership
def list_polls(request: HttpRequest, book_club_id: UUID) -> list[PollOut]:  # noqa: ARG001
    """List all polls for a book club.

    Requires membership in the book club.

    Returns:
        list[PollOut]: List of polls.
    """
    club = request.book_club  # type: ignore[attr-defined]
    polls = BookClubPoll.objects.filter(book_club=club).select_related("owned_by_user").order_by("-created_at")

    return [
        PollOut(
            id=poll.id,
            title=poll.title,
            voting_type=poll.voting_type,
            status=poll.status,
            poll_opens_at=poll.poll_opens_at,
            poll_closes_at=poll.poll_closes_at,
            created_at=poll.created_at,
            owned_by_username=poll.owned_by_user.username,
        )
        for poll in polls
    ]


@router.get("/{book_club_id}/polls/{poll_id}/", response=PollDetailOut)
@require_membership
def get_poll(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> PollDetailOut:  # noqa: ARG001
    """Get poll details with options.

    Requires membership in the book club.

    Returns:
        PollDetailOut: Poll details with options.
    """
    club = request.book_club  # type: ignore[attr-defined]
    user = request.auth

    poll = (
        BookClubPoll.objects.filter(id=poll_id, book_club=club)
        .select_related("owned_by_user")
        .prefetch_related("options__book", "options__added_by_user")
        .first()
    )

    if not poll:
        raise HttpError(404, "Poll not found")

    options = [
        PollOptionOut(
            id=opt.id,
            book=BookOut(
                id=opt.book.id,
                title=opt.book.title,
                author=opt.book.author,
                cover_url_small=opt.book.cover_url_small,
                cover_url_medium=opt.book.cover_url_medium,
            ),
            option_index=opt.option_index,
            added_by_username=opt.added_by_user.username if opt.added_by_user else None,
            vote_count=opt.get_total_votes(),
        )
        for opt in poll.options.all()
    ]

    return PollDetailOut(
        id=poll.id,
        title=poll.title,
        voting_type=poll.voting_type,
        status=poll.status,
        poll_opens_at=poll.poll_opens_at,
        poll_closes_at=poll.poll_closes_at,
        created_at=poll.created_at,
        owned_by_username=poll.owned_by_user.username,
        options=options,
        user_has_voted=poll.has_user_voted(user),
    )
