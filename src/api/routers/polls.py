"""Poll router for poll endpoints."""

from uuid import UUID

from django.http import HttpRequest
from ninja import Router
from ninja.errors import HttpError

from api.permissions import require_membership
from api.schemas.polls import BookOut, PollDetailOut, PollOptionOut, PollOut, VoteIn, VoteOptionOut, VoteOut
from core.models import BookClubPoll, BookClubPollVote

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


@router.post("/{book_club_id}/polls/{poll_id}/vote/", response={201: VoteOut})
@require_membership
def submit_vote(
    request: HttpRequest,
    book_club_id: UUID,  # noqa: ARG001
    poll_id: UUID,
    payload: VoteIn,
) -> tuple[int, VoteOut]:
    """Submit a vote for a poll.

    Requires membership in the book club.

    Returns:
        VoteOut: The created vote.

    Raises:
        404: Poll not found.
        400: Poll is not open for voting or user has already voted.
    """
    club = request.book_club  # type: ignore[attr-defined]
    user = request.auth

    poll = BookClubPoll.objects.filter(id=poll_id, book_club=club).first()
    if not poll:
        raise HttpError(404, "Poll not found")

    if not poll.is_open:
        raise HttpError(400, "Poll is not open for voting")

    if poll.has_user_voted(user):
        raise HttpError(400, "You have already voted in this poll")

    # Create the vote using the model manager
    vote = BookClubPollVote.objects.create_vote(
        poll=poll,
        user=user,
        option_ranks=payload.option_ranks,
    )

    # Build response
    vote_options = [
        VoteOptionOut(
            option_id=vo.option.id,
            book_title=vo.option.book.title,
            rank=vo.rank,
        )
        for vo in vote.vote_options.select_related("option__book").all()
    ]

    return 201, VoteOut(
        id=vote.id,
        poll_id=poll.id,
        created_at=vote.created_at,
        options=vote_options,
    )


@router.get("/{book_club_id}/polls/{poll_id}/my-vote/", response=VoteOut)
@require_membership
def get_my_vote(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> VoteOut:  # noqa: ARG001
    """Get the current user's vote for a poll.

    Requires membership in the book club.

    Returns:
        VoteOut: The user's vote.

    Raises:
        404: Poll not found or user has not voted.
    """
    club = request.book_club  # type: ignore[attr-defined]
    user = request.auth

    poll = BookClubPoll.objects.filter(id=poll_id, book_club=club).first()
    if not poll:
        raise HttpError(404, "Poll not found")

    vote = BookClubPollVote.objects.filter(poll=poll, user=user).prefetch_related("vote_options__option__book").first()
    if not vote:
        raise HttpError(404, "You have not voted in this poll")

    vote_options = [
        VoteOptionOut(
            option_id=vo.option.id,
            book_title=vo.option.book.title,
            rank=vo.rank,
        )
        for vo in vote.vote_options.all()
    ]

    return VoteOut(
        id=vote.id,
        poll_id=poll.id,
        created_at=vote.created_at,
        options=vote_options,
    )


@router.delete("/{book_club_id}/polls/{poll_id}/my-vote/", response={204: None})
@require_membership
def delete_my_vote(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> tuple[int, None]:  # noqa: ARG001
    """Delete the current user's vote for a poll.

    Requires membership in the book club.

    Returns:
        204: No content on success.

    Raises:
        404: Poll not found or user has not voted.
        400: Poll is not open for voting.
    """
    club = request.book_club  # type: ignore[attr-defined]
    user = request.auth

    poll = BookClubPoll.objects.filter(id=poll_id, book_club=club).first()
    if not poll:
        raise HttpError(404, "Poll not found")

    if not poll.is_open:
        raise HttpError(400, "Cannot delete vote: poll is not open for voting")

    vote = BookClubPollVote.objects.filter(poll=poll, user=user).first()
    if not vote:
        raise HttpError(404, "You have not voted in this poll")

    vote.delete()
    return 204, None
