"""Home and profile views."""

from __future__ import annotations

from typing import TYPE_CHECKING

from actstream.models import Action
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import BooleanField, Case, Exists, OuterRef, Prefetch, Q, Value, When
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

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
)

if TYPE_CHECKING:
    from django.http import HttpRequest

# Maximum number of items to show in dashboard sections
MAX_DASHBOARD_POLLS = 5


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
        )

        # Process poll status transitions for all user's book clubs
        BookClubPoll.objects.filter(book_club__members=request.user).process_status_transitions()

        # Get active polls where user hasn't voted
        user_votes_subquery = BookClubPollVote.objects.filter(
            poll=OuterRef("pk"),
            user=request.user,
        )
        now = timezone.now()
        active_polls_queryset = (
            BookClubPoll.objects.filter(book_club__members=request.user)
            .active()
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
        # Show polls that have started OR polls where user can suggest books
        active_polls = []
        for poll in active_polls_queryset:
            poll.user_can_suggest = poll.can_user_add_option(request.user)
            # Include poll if it has started (voting phase) or user can suggest (suggestion phase)
            if poll.has_started or poll.user_can_suggest:
                active_polls.append(poll)
                if len(active_polls) >= MAX_DASHBOARD_POLLS:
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
            .order_by("date_start")[:5]
        )

        # Get unrated books from past meetings
        user_club_ids = list(user_clubs.values_list("id", flat=True))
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
            .order_by("-meeting_at")[:5]
        )

        # Get recent activity from all user's clubs
        club_ids_list = [str(club.id) for club in user_clubs]
        recent_activity = Action.objects.filter(
            action_object_content_type__model="bookclub",
            action_object_object_id__in=club_ids_list,
        ).order_by("-timestamp")[:10]

        # Stats
        total_clubs = user_clubs.count()
        active_polls_count = len(active_polls)
        upcoming_meetings_count = upcoming_meetings.count()

        context = {
            "user_clubs": user_clubs,
            "active_polls": active_polls,
            "upcoming_meetings": upcoming_meetings,
            "unrated_meetings": unrated_meetings,
            "recent_activity": recent_activity,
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

    GET: Display user profile with editable form for first/last name.
    POST: Process form submission and update user profile.

    Returns a full page on GET or partial update on POST via Datastar.
    """
    if request.method == "POST":
        form = UserProfileForm(request.POST)
        if form.is_valid():
            # Update user's first and last name
            request.user.first_name = form.cleaned_data["first_name"]
            request.user.last_name = form.cleaned_data["last_name"]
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
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
        }
    )

    return TemplateResponse(
        request,
        "core/profile.html",
        {
            "form": form,
        },
    )


@require_POST
def set_timezone_view(request: HttpRequest) -> HttpResponse:
    """Handle timezone setting from client-side JavaScript.

    The TimezoneMiddleware handles storing the timezone in the session.
    This view just returns a success response.
    """
    request.session["django_timezone"] = request.POST["timezone"]
    return HttpResponse(status=204)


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
