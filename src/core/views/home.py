"""Home and profile views."""

from __future__ import annotations

from typing import TYPE_CHECKING

from actstream.models import Action
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import BooleanField, Case, Exists, OuterRef, Prefetch, Q, Value, When
from django.db.models.functions import Lower
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from core.forms import UserProfileForm
from core.models import (
    BookClub,
    BookClubMembership,
    BookClubPoll,
    BookClubPollVote,
    BookClubRating,
    Meeting,
    MeetingAvailability,
    MeetingProposal,
    User,
)

if TYPE_CHECKING:
    from django.http import HttpRequest

# Maximum number of items to show in dashboard sections
MAX_DASHBOARD_ACTIVITIES = 5
# Fetch this many per club per action type, to be safe about
# ensuring we can appropriately show badges for all clubs
ACTION_ITEMS_PER_CLUB = 10
MAX_ACTION_BADGE_DISPLAY = 5  # Show "5+" if more than this

# Pagination settings for global activity list
ACTIVITIES_PER_PAGE = 10
PAGINATION_SLOTS = 5
PAGINATION_EDGE_THRESHOLD = 2


def get_visible_page_numbers(current_page: int, total_pages: int) -> list[int | None]:
    """Generate exactly 5 pagination slots for consistent UI width.

    Returns a list where integers are page numbers and None represents ellipsis.

    Examples:
        Page 1 of 20:  [1, 2, None, 19, 20]
        Page 10 of 20: [1, None, 10, None, 20]
        Page 20 of 20: [1, 2, None, 19, 20]
    """
    if total_pages <= 1:
        return [1] if total_pages == 1 else []

    if total_pages <= PAGINATION_SLOTS:
        return list(range(1, total_pages + 1))

    # Near edges: show first two and last two with ellipsis in middle
    if current_page <= PAGINATION_EDGE_THRESHOLD or current_page >= total_pages - 1:
        return [1, 2, None, total_pages - 1, total_pages]
    # Middle: show first, current, last with ellipsis on both sides
    return [1, None, current_page, None, total_pages]


@require_GET
def index_view(request: HttpRequest) -> TemplateResponse:
    """Render the main index page.

    Shows landing page for unauthenticated users and dashboard for authenticated users.
    For authenticated users, fetches:
    - Book clubs the user is a member of
    - Active polls the user hasn't voted on
    - Upcoming meeting proposals
    - Unrated books
    - Recent activity across all clubs
    """
    context = {}

    if request.user.is_authenticated:
        # Get user's book clubs with current book info
        user_clubs = (
            BookClub.objects.filter(members=request.user)
            .select_related("current_book")
            .prefetch_related(
                Prefetch(
                    "memberships",
                    queryset=BookClubMembership.objects.filter(user=request.user),
                )
            )
            .order_by(Lower("name"))
        )

        # Get club IDs for query limits (10 items per club per type)
        user_club_ids = list(user_clubs.values_list("id", flat=True))
        action_items_limit = ACTION_ITEMS_PER_CLUB * len(user_club_ids) if user_club_ids else ACTION_ITEMS_PER_CLUB

        # Process poll status transitions for all user's book clubs
        BookClubPoll.objects.filter(book_club__members=request.user).process_status_transitions()

        # Get active and draft polls where user hasn't voted
        user_votes_subquery = BookClubPollVote.objects.filter(
            poll=OuterRef("pk"),
            user=request.user,
        )
        now = timezone.now()
        active_polls_queryset = (
            BookClubPoll.objects.filter(book_club__members=request.user)
            .filter(status__in=[BookClubPoll.Status.ACTIVE, BookClubPoll.Status.DRAFT])
            .annotate(
                user_has_voted=Exists(user_votes_subquery),
                has_started=Case(
                    When(poll_opens_at__lte=now, then=Value(value=True)),
                    default=Value(value=False),
                    output_field=BooleanField(),
                ),
            )
            .filter(user_has_voted=False)
            .select_related("book_club")
            .prefetch_related("options")
        )

        # Filter and annotate polls for display
        # Show polls that have started OR polls where user is a designated suggestor
        active_polls = []
        for poll in active_polls_queryset:
            # Type assertion: we know user is User since is_authenticated check passed
            # Include poll if it has started (voting phase) or user is a suggestor (suggestion phase)
            if poll.has_started or poll.is_poll_suggestor(request.user):  # type: ignore[arg-type]
                active_polls.append(poll)
                if len(active_polls) >= action_items_limit:
                    break

        # Get upcoming meeting proposals and scheduled meetings
        user_availability_subquery = MeetingAvailability.objects.filter(
            proposal=OuterRef("pk"),
            user=request.user,
        )

        # Get scheduled meetings (via proposals with meetings) + open proposals
        upcoming_meetings = (
            MeetingProposal.objects.filter(
                book_club__members=request.user,
                date_end__gte=now.date(),
            )
            .filter(Q(status="scheduled") | Q(status="open"))
            .annotate(user_has_responded=Exists(user_availability_subquery))
            .select_related("book_club", "meeting")
            .order_by("date_start")[:action_items_limit]
        )

        # Get unrated books from past meetings
        user_ratings_subquery = BookClubRating.objects.filter(
            meeting=OuterRef("pk"),
            rated_by_user=request.user,
        )
        unrated_meetings = (
            Meeting.objects.filter(
                book_club_id__in=user_club_ids,
                meeting_at__lte=now,
            )
            .annotate(user_has_rated=Exists(user_ratings_subquery))
            .filter(user_has_rated=False)
            .select_related("book", "book_club")
            .order_by("-meeting_at")[:action_items_limit]
        )

        # Get recent activities across all user's book clubs
        recent_activities = (
            Action.objects.filter(action_object_object_id__in=[str(cid) for cid in user_club_ids])
            .select_related("actor_content_type", "target_content_type", "action_object_content_type")
            .order_by("-timestamp")[:MAX_DASHBOARD_ACTIVITIES]
        )

        # Organize action items by book club
        club_actions: dict = {club.id: {"polls": [], "proposals": [], "unrated_books": []} for club in user_clubs}

        for poll in active_polls:
            club_actions[poll.book_club_id]["polls"].append(poll)

        for proposal in upcoming_meetings:
            if proposal.status == "open" and not proposal.user_has_responded:
                club_actions[proposal.book_club_id]["proposals"].append(proposal)

        for meeting in unrated_meetings:
            club_actions[meeting.book_club_id]["unrated_books"].append(meeting)

        # Attach action items to each club for easier template access
        user_clubs_with_actions = []
        for club in user_clubs:
            club.action_items = club_actions.get(club.id, {"polls": [], "proposals": [], "unrated_books": []})
            # Calculate total actions count for easy access in template
            club.total_actions = (
                len(club.action_items["polls"])
                + len(club.action_items["proposals"])
                + len(club.action_items["unrated_books"])
            )
            user_clubs_with_actions.append(club)

        # Stats
        total_clubs = len(user_clubs_with_actions)
        active_polls_count = len(active_polls)
        upcoming_meetings_count = upcoming_meetings.count()

        context = {
            "user_clubs": user_clubs_with_actions,
            "recent_activities": recent_activities,
            "stats": {
                "total_clubs": total_clubs,
                "active_polls": active_polls_count,
                "upcoming_meetings": upcoming_meetings_count,
            },
        }

    template = "core/index_dashboard.html" if request.user.is_authenticated else "core/index_landing.html"
    return TemplateResponse(request, template, context)


@require_http_methods(["GET", "POST"])
@login_required
def profile_view(request: HttpRequest) -> TemplateResponse:
    """Render the user profile page and handle profile updates.

    GET: Display user profile with editable form for username, first name, last name,
         Goodreads profile, and profile picture.
    POST: Process form submission and update user profile, including image upload/removal.

    Returns a full page on GET or partial update on POST via Datastar.
    """
    if request.method == "POST":
        form = UserProfileForm(request.POST, request.FILES)
        if form.is_valid():
            # Check if username is unique (exclude current user)
            new_username = form.cleaned_data["username"]
            if User.objects.exclude(pk=request.user.pk).filter(username=new_username).exists():
                messages.error(request, "This username is already taken. Please choose another.")
                return TemplateResponse(
                    request,
                    "core/profile.html",
                    {
                        "form": form,
                    },
                )

            # Update user's username, first name, last name, and Goodreads profile
            request.user.username = new_username
            request.user.first_name = form.cleaned_data["first_name"]
            request.user.last_name = form.cleaned_data["last_name"]
            request.user.goodreads_url = form.cleaned_data["goodreads_profile"]

            # Handle profile picture
            if form.cleaned_data.get("remove_profile_picture"):
                # Delete old picture file
                if request.user.profile_picture:
                    request.user.profile_picture.delete(save=False)
                request.user.profile_picture = None
            elif form.cleaned_data.get("profile_picture"):
                from core.utils import process_profile_image  # noqa: PLC0415

                # Delete old picture if it exists
                if request.user.profile_picture:
                    request.user.profile_picture.delete(save=False)

                # Process and save new picture
                processed_image = process_profile_image(form.cleaned_data["profile_picture"])
                request.user.profile_picture.save(
                    processed_image.name,
                    processed_image,
                    save=False,
                )

            request.user.save()
            messages.success(request, "Profile updated successfully!")

            # Return partial update for the profile info section
            return TemplateResponse(
                request,
                "core/profile.html",
                {
                    "form": form,
                },
            )

        # Form has errors - return partial with error messages
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))

        return TemplateResponse(
            request,
            "core/profile.html",
            {
                "form": form,
            },
        )

    # GET request - show the form with current values
    form = UserProfileForm(
        initial={
            "username": request.user.username,
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
            "goodreads_profile": request.user.goodreads_url,
        }
    )

    return TemplateResponse(
        request,
        "core/profile.html",
        {
            "form": form,
        },
    )


@require_GET
@login_required
def user_ratings_view(request: HttpRequest) -> TemplateResponse:
    """Render the user's ratings page showing all books they've rated across all clubs.

    Displays:
    - When the user marked the book as read (created_at)
    - What they rated it (rating)
    - What book club it was for (book_club)
    - When the meeting happened (meeting_at)
    """
    # Get all ratings for the current user, ordered by when marked as read, then by meeting date
    ratings = (
        BookClubRating.objects.filter(rated_by_user=request.user)
        .select_related(
            "meeting__book",
            "meeting__book_club",
        )
        .order_by("-created_at", "-meeting__meeting_at")
    )

    return TemplateResponse(
        request,
        "core/user_ratings.html",
        {
            "ratings": ratings,
        },
    )


@require_GET
@login_required
def global_activity_list_view(request: HttpRequest) -> TemplateResponse:
    """Render the full activity list page across all user's book clubs with pagination.

    GET: Returns full page with paginated activities.
         Accepts ?page=N query param for page navigation.
         When fetched via Datastar, returns partial HTML fragment for merging.
    """
    page_number = request.GET.get("page", 1)

    # Get user's book club IDs
    user_club_ids = list(BookClub.objects.filter(members=request.user).values_list("id", flat=True))

    # Query activities across all user's book clubs
    activities_qs = (
        Action.objects.filter(action_object_object_id__in=[str(cid) for cid in user_club_ids])
        .select_related("actor_content_type", "target_content_type", "action_object_content_type")
        .order_by("-timestamp")
    )

    paginator = Paginator(activities_qs, ACTIVITIES_PER_PAGE)
    page_obj = paginator.get_page(page_number)
    page_numbers = get_visible_page_numbers(page_obj.number, paginator.num_pages)

    context = {
        "activities": page_obj.object_list,
        "page_obj": page_obj,
        "page_numbers": page_numbers,
    }

    if request.headers.get("datastar-request"):
        return TemplateResponse(request, "core/_global_activity_list_partial.html", context)
    return TemplateResponse(request, "core/global_activity_list.html", context)
