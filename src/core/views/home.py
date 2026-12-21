"""Home and profile views."""

from __future__ import annotations

import json
import random
from itertools import groupby
from typing import TYPE_CHECKING

import posthog
from actstream.models import Action
from django.conf import settings as django_settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import BooleanField, Case, Exists, OuterRef, Prefetch, Q, Value, When
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.forms import NotificationPreferencesForm, RatingScalePreferenceForm, UserFeedbackForm, UserProfileForm
from core.install_tip import ios_install_tip
from core.models import (
    BookClub,
    BookClubMembership,
    BookClubPoll,
    BookClubPollVote,
    BookClubRating,
    BookRecommendation,
    CustomRatingScaleVersion,
    GlobalBookRanking,
    GoblinFedBook,
    GoblinProfile,
    Meeting,
    MeetingAvailability,
    MeetingProposal,
    User,
    UserFeedback,
    UserSticker,
)
from core.notifications.subscriptions import remove_push_subscription, save_push_subscription
from core.services.club_activity import MERGE_WINDOW, ActivityGroup, merge_runs
from core.services.wrapped import (
    club_wrapped_today,
    clubs_with_wrapped_ready,
    default_wrapped_year,
    wrapped_closes_on,
)
from core.utils import process_profile_image, send_feedback_email
from core.views.navigation import resolve_profile_back_navigation

if TYPE_CHECKING:
    from uuid import UUID

    from django.http import HttpRequest, HttpResponseRedirect

# Maximum number of items to show in dashboard sections
MAX_DASHBOARD_ACTIVITIES = 5
# Fetch this many per club per action type, to be safe about
# ensuring we can appropriately show badges for all clubs
ACTION_ITEMS_PER_CLUB = 10

# Home shows compact club cards from this many clubs; members in one or two clubs keep the full cards
COMPACT_CLUB_CARDS_FROM = 3

MAX_ACTION_BADGE_DISPLAY = 5  # Show "5+" if more than this

# Pagination settings for global activity list
ACTIVITIES_PER_PAGE = 10
PAGINATION_SLOTS = 5
PAGINATION_EDGE_THRESHOLD = 2


def _get_user_clubs_ordered(user: User) -> list[BookClub]:
    """Get user's book clubs in display order.

    Returns clubs ordered by user's custom display_order if set,
    otherwise alphabetically by name. Clubs without a display_order
    appear after ordered clubs, sorted alphabetically.
    """
    user_clubs_qs = (
        BookClub.objects.filter(members=user)
        .select_related("current_book")
        .prefetch_related(
            Prefetch(
                "memberships",
                queryset=BookClubMembership.objects.filter(user=user).select_related("role"),
            )
        )
    )

    # Check if user has custom ordering set
    membership_orders = dict(BookClubMembership.objects.filter(user=user).values_list("book_club_id", "display_order"))
    has_custom_order = any(order is not None for order in membership_orders.values())

    if has_custom_order:
        # Sort in Python: custom ordered first (by display_order), then NULL (alphabetically)
        user_clubs = list(user_clubs_qs)
        user_clubs.sort(
            key=lambda c: (
                membership_orders.get(c.id) is None,
                membership_orders.get(c.id) or 0,
                c.name.lower(),
            )
        )
        return user_clubs

    # Default alphabetical ordering
    return list(user_clubs_qs.order_by(Lower("name")))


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
def index_view(request: HttpRequest) -> TemplateResponse | HttpResponseRedirect:
    """Show the dashboard or send signed-out visitors to sign in."""
    if not request.user.is_authenticated:
        return redirect("account_login")

    # Get user's book clubs in display order (custom or alphabetical)
    user_clubs = _get_user_clubs_ordered(request.user)  # type: ignore[arg-type]

    # Get club IDs for query limits (10 items per club per type)
    user_club_ids = [club.id for club in user_clubs]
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
                When(status=BookClubPoll.Status.ACTIVE, then=Value(value=True)),
                default=Value(value=False),
                output_field=BooleanField(),
            ),
        )
        .filter(user_has_voted=False)
        .select_related("book_club")
        .prefetch_related("options")
    )

    # Filter and annotate polls for display
    # Show polls that have started OR polls where user is a designated suggester
    active_polls = []
    for poll in active_polls_queryset:
        # Type assertion: we know user is User since is_authenticated check passed
        # Include poll if it has started (voting phase) or user is a suggester (suggestion phase)
        if poll.has_started or poll.is_poll_suggester(request.user):  # type: ignore[arg-type]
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
        )
        .filter(Q(status="scheduled") | Q(status="open"))
        .annotate(user_has_responded=Exists(user_availability_subquery))
        .select_related("book_club", "meeting")
        .order_by("closes_at")[:action_items_limit]
    )

    # Get current books that user hasn't rated
    # First, get all current book IDs from user's clubs
    current_book_ids = [club.current_book_id for club in user_clubs if club.current_book_id]

    # Query user's ratings for current books in their clubs
    user_current_book_ratings = set(
        BookClubRating.objects.filter(
            rated_by_user=request.user,
            book_club_id__in=user_club_ids,
            book_id__in=current_book_ids,
        ).values_list("book_club_id", flat=True)
    )

    # Build list of clubs with unrated current books
    unrated_current_books = [
        club for club in user_clubs if club.current_book_id and club.id not in user_current_book_ratings
    ]

    # Get recent activities across all user's book clubs, with runs by one member merged into one line
    latest_actions = (
        Action.objects.filter(action_object_object_id__in=[str(cid) for cid in user_club_ids])
        .select_related("actor_content_type", "target_content_type", "action_object_content_type")
        .prefetch_related("actor", "target", "action_object")
        .order_by("-timestamp")[:MERGE_WINDOW]
    )
    recent_activities = merge_runs([ActivityGroup.from_action(action) for action in latest_actions])[
        :MAX_DASHBOARD_ACTIVITIES
    ]

    # Organize action items by book club
    club_actions: dict = {club.id: {"polls": [], "proposals": [], "unrated_books": []} for club in user_clubs}

    for poll in active_polls:
        club_actions[poll.book_club_id]["polls"].append(poll)

    for proposal in upcoming_meetings:
        if proposal.status == "open" and not proposal.user_has_responded:
            club_actions[proposal.book_club_id]["proposals"].append(proposal)

    for club in unrated_current_books:
        club_actions[club.id]["unrated_books"].append(club)

    # Each club's next meeting, with the user's own RSVP, for the card's "Next meeting" line
    next_meetings = Meeting.objects.next_by_club(user_club_ids, request.user)  # type: ignore[arg-type]

    # Attach action items to each club for easier template access
    user_clubs_with_actions = []
    for club in user_clubs:
        club.next_meeting = next_meetings.get(club.id)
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

    # Calculate global unranked books count for comparison badge
    global_rated_book_ids = set(
        BookClubRating.objects.filter(
            rated_by_user=request.user,
            rating__isnull=False,
        ).values_list("book_id", flat=True)
    )
    global_ranked_book_ids = set(GlobalBookRanking.objects.filter(user=request.user).values_list("book_id", flat=True))
    global_unranked_books_count = len(global_rated_book_ids - global_ranked_book_ids)

    # PageGoblin Wrapped: a button for each club whose recap is ready, while Wrapped is open
    wrapped_clubs = clubs_with_wrapped_ready(request.user, user_clubs_with_actions)
    wrapped_year = default_wrapped_year(club_wrapped_today(wrapped_clubs[0]) if wrapped_clubs else None)

    context = {
        "wrapped_clubs": wrapped_clubs,
        "wrapped_year": wrapped_year,
        "wrapped_closes_on": wrapped_closes_on(wrapped_year) if wrapped_clubs else None,
        "user_clubs": user_clubs_with_actions,
        # Most members are in one or two clubs and get full cards; only longer lists get compact ones
        "compact_club_cards": len(user_clubs_with_actions) >= COMPACT_CLUB_CARDS_FROM,
        "recent_activities": recent_activities,
        "global_unranked_books_count": global_unranked_books_count,
        # The global ranking card only helps once someone has rated a book
        "has_rated_books": bool(global_rated_book_ids),
        "ios_install_tip": ios_install_tip(request),
        "stats": {
            "total_clubs": total_clubs,
            "active_polls": active_polls_count,
            "upcoming_meetings": upcoming_meetings_count,
        },
    }
    return TemplateResponse(request, "core/index_dashboard.html", context)


def _handle_profile_picture_update(request: HttpRequest, form: UserProfileForm) -> str | None:
    """Handle profile picture update or removal.

    Returns a warning message if update was blocked, None otherwise.
    """
    if form.cleaned_data.get("remove_profile_picture"):
        # Delete old picture file
        if request.user.profile_picture:
            request.user.profile_picture.delete(save=False)
        request.user.profile_picture = None
        return None

    if not form.cleaned_data.get("profile_picture"):
        return None

    # Block photo uploads for demo users
    if getattr(request.user, "is_demo", False):
        return "Photo uploads are disabled in demo mode."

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
    return None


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

            # Handle profile picture (disabled for demo users)
            warning = _handle_profile_picture_update(request, form)
            if warning:
                messages.warning(request, warning)

            request.user.save()

            # Track profile update
            with posthog.new_context():
                posthog.identify_context(str(request.user.id))
                posthog.capture(
                    "profile_updated",
                    properties={
                        "updated_fields": [
                            field
                            for field in ["username", "first_name", "last_name", "goodreads_profile", "profile_picture"]
                            if form.cleaned_data.get(field) or form.cleaned_data.get(f"remove_{field}")
                        ],
                        "$set": {"email": request.user.email, "name": request.user.get_full_name()},
                    },
                )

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


# Navigation map for public profile back button
# Format: key -> (back_text_template, url_name, needs_book_club_id, url_fragment)
_PUBLIC_PROFILE_BACK_NAVIGATION: dict[str, tuple[str, str, bool, str]] = {
    "members": ("{club_name}", "book_club_detail", True, "#members"),
    "stats": ("{club_name} Stats", "book_club_stats", True, ""),
    "overview": ("{club_name}", "book_club_detail", True, "#overview"),
    "books": ("{club_name}", "book_club_detail", True, "#books"),
    "meetings": ("{club_name}", "book_club_detail", True, "#meetings"),
    "activity": ("{club_name} Activity", "activity_list", True, ""),
}


def _sticker_shelf(profile_user: User, visible_club_ids: set[UUID] | None) -> list[dict[str, object]]:
    """Build the sticker shelf for a public profile: one tile per kind of sticker, newest first.

    A sticker earned more than once (First to Rate, or a streak in several clubs) shows as one
    tile with a count and when it was last earned, so a long-time member's shelf stays short.

    The profile page is public, so a tile only names a club and book when the viewer can see
    that club: the profile owner (``visible_club_ids`` is None) or a member of a club they share.
    Everyone else sees the sticker, the count and when it was earned.
    """
    stickers = UserSticker.objects.filter(user=profile_user).select_related("book", "book_club")

    groups: dict[str, list[UserSticker]] = {}
    for sticker in stickers:  # newest first, so each group's first sticker is its latest
        groups.setdefault(sticker.sticker, []).append(sticker)

    shelf = []
    for group in groups.values():
        latest = group[0]
        club_ids = {sticker.book_club_id for sticker in group}
        show_club = len(club_ids) == 1 and (visible_club_ids is None or latest.book_club_id in visible_club_ids)
        show_book = len(group) == 1 and show_club and latest.book is not None
        shelf.append(
            {
                "definition": latest.definition,
                "awarded_at": latest.awarded_at,
                "count": len(group),
                "book_club_name": latest.book_club.name if show_club else None,
                "book_title": latest.book.title if show_book and latest.book else None,
            }
        )
    return shelf


@require_GET
def public_profile_view(request: HttpRequest, username: str) -> TemplateResponse:
    """Display a public user profile page.

    Shows the user's profile picture and username, and to the owner their Pet Goblin.
    This page is publicly accessible (no login required). A signed-in member
    viewing someone else also sees the clubs they share and the books they
    both rated in those clubs.

    Args:
        request: The HTTP request.
        username: The username to look up (case-insensitive).

    Returns:
        TemplateResponse with profile data, or 404 if user not found.
    """
    profile_user = get_object_or_404(User, username__iexact=username)
    is_owner = request.user.is_authenticated and request.user.pk == profile_user.pk
    # The Pet Goblin card only shows on your own profile: on someone else's, its
    # "0 books devoured" sat above the books you'd rated together and read like a bug
    books_eaten_count = GoblinFedBook.objects.filter(user=profile_user).count() if is_owner else 0
    goblin_level = _get_goblin_level(books_eaten_count)

    try:
        goblin_name = profile_user.goblin_profile.name
    except GoblinProfile.DoesNotExist:
        goblin_name = "Goblin"

    is_other_member = request.user.is_authenticated and request.user.pk != profile_user.pk
    shared_clubs = list(BookClub.objects.shared_by(request.user, profile_user)) if is_other_member else []
    shared_reads = BookClubRating.objects.read_together(request.user, profile_user) if shared_clubs else []
    has_historical_ratings = any(
        read.viewer_rating.is_historical or (read.other_rating_visible and read.other_rating.is_historical)
        for read in shared_reads
    )
    stickers = _sticker_shelf(profile_user, None if is_owner else {club.id for club in shared_clubs})
    # Recommendations are club content: show the owner all of theirs, and others only those in clubs they share
    recommendations = (
        list(BookRecommendation.objects.made_by(profile_user, None if is_owner else {club.id for club in shared_clubs}))
        if is_owner or shared_clubs
        else []
    )

    back_url, back_text = resolve_profile_back_navigation(
        request,
        _PUBLIC_PROFILE_BACK_NAVIGATION,
        default_url=reverse("index"),
        default_text="Dashboard",
    )

    return TemplateResponse(
        request,
        "core/public_profile.html",
        {
            "profile_user": profile_user,
            "is_owner": is_owner,
            "books_eaten_count": books_eaten_count,
            "goblin_level": goblin_level,
            "goblin_name": goblin_name,
            "is_other_member": is_other_member,
            "shared_clubs": shared_clubs,
            "shared_reads": shared_reads,
            "has_historical_ratings": has_historical_ratings,
            "stickers": stickers,
            "recommendations": recommendations,
            "back_url": back_url,
            "back_text": back_text,
        },
    )


@require_GET
@login_required
def user_ratings_view(request: HttpRequest) -> TemplateResponse:
    """Render the user's ratings page showing all books they've rated across all clubs.

    Ratings are grouped by the year they were made (in the member's time zone), newest first.
    Each row shows the book, what they rated it, the club and the day they rated it.
    """
    # Get all ratings for the current user, ordered by when rated
    ratings = list(
        BookClubRating.objects.filter(rated_by_user=request.user)
        .select_related("book", "book_club")
        .order_by("-created_at")
    )
    ratings_by_year = [
        {"year": year, "ratings": list(group)}
        for year, group in groupby(ratings, key=lambda r: timezone.localtime(r.created_at).year)
    ]

    return TemplateResponse(
        request,
        "core/user_ratings.html",
        {
            "ratings": ratings,
            "ratings_by_year": ratings_by_year,
            "has_historical_ratings": any(r.is_historical for r in ratings),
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
        .prefetch_related("actor", "target", "action_object")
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


@require_http_methods(["GET", "POST"])
@login_required
def dashboard_manage_view(request: HttpRequest) -> TemplateResponse | HttpResponseRedirect:
    """Manage dashboard settings including book club ordering.

    GET: Display book clubs in current order with drag-and-drop reordering.
    POST: Save new custom order for book clubs.
    """
    # Get user's memberships with book clubs
    memberships = BookClubMembership.objects.filter(user=request.user).select_related("book_club")

    # Determine current order: custom first (by display_order), then NULL (alphabetically)
    has_custom_order = memberships.filter(display_order__isnull=False).exists()

    # Convert to list for sorting
    memberships_list = list(memberships)

    # Sort: custom ordered first (by display_order), then NULL (alphabetically by name)
    memberships_list.sort(key=lambda m: (m.display_order is None, m.display_order or 0, m.book_club.name.lower()))

    if request.method == "POST":
        # Parse the ordered membership IDs from form
        club_order_json = request.POST.get("club_order", "[]")
        try:
            ordered_ids = json.loads(club_order_json)
        except json.JSONDecodeError:
            messages.error(request, "Invalid order data.")
            return redirect("dashboard_manage")

        # Update display_order for each membership
        membership_map = {str(m.id): m for m in memberships_list}
        memberships_to_update = []
        for position, membership_id in enumerate(ordered_ids, start=1):
            if membership_id in membership_map:
                membership = membership_map[membership_id]
                membership.display_order = position
                memberships_to_update.append(membership)

        # Bulk update
        if memberships_to_update:
            BookClubMembership.objects.bulk_update(memberships_to_update, ["display_order"])

        messages.success(request, "Book club order saved!")
        return redirect("index")

    return TemplateResponse(
        request,
        "core/dashboard_manage.html",
        {
            "memberships": memberships_list,
            "has_custom_order": has_custom_order,
        },
    )


@require_POST
@login_required
def dashboard_reset_order_view(request: HttpRequest) -> HttpResponseRedirect:
    """Reset book club order to alphabetical (NULL all display_order values)."""
    BookClubMembership.objects.filter(user=request.user).update(display_order=None)
    messages.success(request, "Book club order reset to alphabetical.")
    return redirect("index")


@login_required
def feedback_view(request: HttpRequest) -> TemplateResponse:
    """Handle user feedback submission form.

    GET: Display feedback form
    POST: Process submission, save to database, send email notification
    """
    if request.method == "POST":
        form = UserFeedbackForm(request.POST, request.FILES)
        if form.is_valid():
            # Create feedback instance
            feedback = UserFeedback(
                user=request.user,
                feedback_type=form.cleaned_data["feedback_type"],
                description=form.cleaned_data["description"],
                git_commit_sha=django_settings.GIT_COMMIT_SHA,
            )

            # Process screenshot if provided
            if form.cleaned_data.get("screenshot"):
                processed_image = process_profile_image(
                    form.cleaned_data["screenshot"],
                    max_size=(800, 800),  # Smaller than profile pics for email
                )
                feedback.screenshot.save(processed_image.name or "screenshot.jpg", processed_image, save=False)

            # Save to database first
            feedback.save()

            # Track feedback submission
            with posthog.new_context():
                posthog.identify_context(str(request.user.id))
                posthog.capture(
                    "feedback_submitted",
                    properties={
                        "feedback_type": form.cleaned_data["feedback_type"],
                        "has_screenshot": bool(form.cleaned_data.get("screenshot")),
                    },
                )

            # Try to send email (skip for demo users)
            is_demo = getattr(request.user, "is_demo", False)
            if is_demo:
                messages.success(request, "Thank you for your feedback! (Email notifications disabled in demo mode)")
            else:
                email_success = send_feedback_email(feedback)

                if email_success:
                    feedback.email_sent = True
                    feedback.email_sent_at = timezone.now()
                    feedback.save()
                    messages.success(request, "Thank you for your feedback! We've received your submission.")
                else:
                    messages.warning(
                        request,
                        "Your feedback was saved, but we couldn't send the email notification. "
                        "We'll still review it soon!",
                    )

            # Return empty form for additional submissions
            return TemplateResponse(
                request,
                "core/feedback.html",
                {"form": UserFeedbackForm()},
            )

        # Form has errors
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))

        return TemplateResponse(request, "core/feedback.html", {"form": form})

    # GET request
    return TemplateResponse(request, "core/feedback.html", {"form": UserFeedbackForm()})


@require_http_methods(["GET", "POST"])
@login_required
def notification_settings_view(request: HttpRequest) -> TemplateResponse | HttpResponseRedirect:
    """Render the notification settings page for push notification subscription.

    GET: Displays the webpush subscription button, current subscription status and
    per-type notification preferences.
    POST: Saves the per-type notification preferences.
    """
    if request.method == "POST":
        preferences_form = NotificationPreferencesForm(request.POST, instance=request.user)
        if preferences_form.is_valid():
            preferences_form.save()
            messages.success(request, "Notification preferences saved.")
            return redirect("account_notifications")
    else:
        preferences_form = NotificationPreferencesForm(instance=request.user)

    vapid_public_key = django_settings.WEBPUSH_SETTINGS.get("VAPID_PUBLIC_KEY", "")
    return TemplateResponse(
        request,
        "core/notification_settings.html",
        {"vapid_public_key": vapid_public_key, "preferences_form": preferences_form},
    )


@require_POST
def save_push_subscription_view(request: HttpRequest) -> HttpResponse:
    """Save or remove this device's push sign-up for the signed-in member.

    Takes the same JSON the browser sent to django-webpush (status_type, subscription,
    browser, user_agent) but keeps one row per device, so pushes don't arrive twice.
    """
    if not request.user.is_authenticated:
        return HttpResponse(status=403)
    try:
        data = json.loads(request.body.decode("utf-8"))
        subscription = data["subscription"]
        endpoint = subscription["endpoint"]
        keys = subscription.get("keys") or {}
        status_type = data["status_type"]
    except ValueError, KeyError, TypeError, AttributeError:
        return HttpResponse(status=400)
    if not isinstance(endpoint, str) or not endpoint.startswith("https://") or len(endpoint) > 500:  # noqa: PLR2004
        return HttpResponse(status=400)

    user: User = request.user  # type: ignore[assignment]
    if status_type == "unsubscribe":
        remove_push_subscription(user, endpoint=endpoint)
        return HttpResponse(status=202)
    if status_type != "subscribe" or not keys.get("auth") or not keys.get("p256dh"):
        return HttpResponse(status=400)
    save_push_subscription(
        user,
        endpoint=endpoint,
        auth=str(keys["auth"])[:100],
        p256dh=str(keys["p256dh"])[:100],
        browser=str(data.get("browser") or "unknown")[:100],
        user_agent=str(data.get("user_agent") or ""),
    )
    return HttpResponse(status=201)


@require_http_methods(["GET", "POST"])
@login_required
def rating_scale_settings_view(request: HttpRequest) -> TemplateResponse | HttpResponseRedirect:
    """Pick the scale you rate books on: each club's, 5 stars, 10 points, or your own words.

    GET: Shows the choice, the current words and what each word converts to in a club.
    POST: Saves the choice. Changed words become a new version, so books already rated
    keep the words (and meaning) they were rated with.
    """
    user: User = request.user  # type: ignore[assignment]
    current_version = CustomRatingScaleVersion.objects.current_for(user)
    if request.method == "POST":
        form = RatingScalePreferenceForm(request.POST)
        if form.is_valid():
            preference = form.cleaned_data["preference"]
            message = f"Saved. You'll rate books on {User.RatingScalePreference(preference).label.lower()}."
            if preference == User.RatingScalePreference.CUSTOM:
                version, created = CustomRatingScaleVersion.objects.save_words(user, form.words_worst_first())
                message = "Saved your words."
                has_older_ratings = (
                    BookClubRating.objects.filter(rated_by_user=user, rating_scale=BookClubRating.RatingScale.CUSTOM)
                    .exclude(custom_scale_version=version)
                    .exists()
                )
                if created and has_older_ratings:
                    message = "Saved your new words. Books you already rated keep the words you used then."
            user.rating_scale_preference = preference
            user.save(update_fields=["rating_scale_preference"])
            messages.success(request, message)
            return redirect("account_rating_scale")
    else:
        form = RatingScalePreferenceForm(
            initial={
                "preference": user.rating_scale_preference,
                "words": current_version.words_best_first if current_version else [],
            }
        )

    return TemplateResponse(
        request,
        "core/rating_scale_settings.html",
        {
            "form": form,
            "current_version": current_version,
            # Best word first, the same order the member enters them.
            "conversions": [
                (word, five, ten)
                for (word, five), (_, ten) in reversed(
                    list(zip(current_version.conversions(5), current_version.conversions(10), strict=True))
                )
            ]
            if current_version
            else [],
            "custom_preference": User.RatingScalePreference.CUSTOM,
        },
    )


# Pet goblin reading milestone thresholds
_GOBLIN_BEGINNER_THRESHOLD = 5
_GOBLIN_INTERMEDIATE_THRESHOLD = 20

# Goblin size scaling (in vh units)
_GOBLIN_MIN_SIZE_VH = 15
_GOBLIN_MAX_SIZE_VH = 70
_GOBLIN_MAX_BOOKS_FOR_SCALING = 50  # Books needed to reach max size

# Messages for different reading milestones (use {name} as placeholder for goblin name)
_GOBLIN_MESSAGES_ZERO = (
    "Oi! {name}'s belly rumbles for literary loot. Feed it a book!",
    "{name} paces hungrily, eyeing empty shelves. No pages to devour yet!",
    "{name} sniffs the air... but there's no fresh book-smell to be found.",
    "The hoard is empty! {name} schemes alone, dreaming of pages to munch.",
    "A goblin without books is like a dragon without gold. Tragic, really.",
    "{name} sharpens its teeth in anticipation. It's ready to chomp some chapters!",
)
_GOBLIN_MESSAGES_BEGINNER = (
    "{name} licks its lips! Those first few books were delicious.",
    "Oi! A promising little hoarder you've got here. Keep the loot coming!",
    "{name} burps contentedly. A few books down, many more to devour!",
    "The other goblins are starting to notice {name}'s growing pile of literary loot.",
    "{name}'s appetite grows with each book it gobbles. More! MORE!",
    "A scrappy start! {name} schemes for bigger and tastier reads.",
)
_GOBLIN_MESSAGES_INTERMEDIATE = (
    "{name} lounges atop a respectable hoard of devoured books. Not bad!",
    "Oi! {name}'s getting plump on all that literary loot. Keep scheming!",
    "{name} has started recruiting other goblins to its book-hoarding crew.",
    "The pages... so many delicious pages! {name} couldn't be happier.",
    "{name} wears reading glasses now. Distinguished little creature!",
    "A well-fed goblin is a happy goblin. {name} is absolutely thriving!",
    "{name} dreams of plot twists and munches on metaphors in its sleep.",
)
_GOBLIN_MESSAGES_ADVANCED = (
    "BEHOLD! {name} atop a mountain of devoured literary loot!",
    "Oi! {name} has achieved legendary book-devourer status!",
    "{name}'s hoard rivals the great libraries. Other goblins whisper its name.",
    "So many books consumed! {name} has transcended into pure literary chaos.",
    "{name} doesn't read books anymore. It ABSORBS them. Terrifying!",
    "The library trembles when {name} approaches. As it should.",
    "A true goblin of culture! {name} could write its own epic at this point.",
    "{name} has seen more plot twists than a scheming goblin council. Impressive!",
)


def _get_goblin_message(books_read_count: int, goblin_name: str) -> str:
    """Select a random goblin message based on books read count."""
    if books_read_count == 0:
        messages = _GOBLIN_MESSAGES_ZERO
    elif books_read_count < _GOBLIN_BEGINNER_THRESHOLD:
        messages = _GOBLIN_MESSAGES_BEGINNER
    elif books_read_count < _GOBLIN_INTERMEDIATE_THRESHOLD:
        messages = _GOBLIN_MESSAGES_INTERMEDIATE
    else:
        messages = _GOBLIN_MESSAGES_ADVANCED

    return random.choice(messages).format(name=goblin_name)  # noqa: S311


def _get_goblin_level(books_eaten_count: int) -> dict[str, str | int | None]:
    """Get goblin level info based on books eaten.

    Returns:
        Dict with 'number' (0-3), 'name' (display name), and 'next_threshold'.
    """
    if books_eaten_count == 0:
        return {"number": 0, "name": "Hungry", "next_threshold": _GOBLIN_BEGINNER_THRESHOLD}
    if books_eaten_count < _GOBLIN_BEGINNER_THRESHOLD:
        return {"number": 1, "name": "Beginner", "next_threshold": _GOBLIN_BEGINNER_THRESHOLD}
    if books_eaten_count < _GOBLIN_INTERMEDIATE_THRESHOLD:
        return {"number": 2, "name": "Intermediate", "next_threshold": _GOBLIN_INTERMEDIATE_THRESHOLD}
    return {"number": 3, "name": "Advanced", "next_threshold": None}


def _get_goblin_size(books_eaten_count: int) -> int:
    """Calculate goblin size in vh based on books eaten.

    Linearly scales from min to max size based on book count.
    """
    scale = min(books_eaten_count / _GOBLIN_MAX_BOOKS_FOR_SCALING, 1.0)
    size_range = _GOBLIN_MAX_SIZE_VH - _GOBLIN_MIN_SIZE_VH
    return int(_GOBLIN_MIN_SIZE_VH + (scale * size_range))


@require_http_methods(["GET", "POST", "PATCH"])
@login_required
def pet_goblin_view(request: HttpRequest) -> TemplateResponse | HttpResponseRedirect:
    """Render the Pet Goblin page and handle feeding/naming.

    GET: Display goblin with books eaten count and pending books to feed.
    POST: Feed a book to the goblin.
    PATCH: Update the goblin's name.

    Displays:
    - The goblin mascot logo (scales with books eaten)
    - Count of books the goblin has eaten
    - Books available to feed (rated but not yet fed)
    - A randomly selected message based on eating progress
    """
    is_datastar = request.headers.get("datastar-request")

    # Get or create the goblin profile
    goblin_profile, _ = GoblinProfile.objects.get_or_create(user=request.user)

    # Handle name update via PATCH
    if request.method == "PATCH":
        patch_data = json.loads(request.body)
        # Datastar sends all signals, so we read "goblinname" (the signal name)
        new_name = patch_data.get("goblinname", "").strip()
        if new_name:
            goblin_profile.name = new_name[:50]  # Enforce max length
            goblin_profile.save(update_fields=["name", "updated_at"])
        if not is_datastar:
            return redirect("pet_goblin")

    # Get all unique book IDs the user has rated
    rated_book_ids = set(
        BookClubRating.objects.filter(
            rated_by_user=request.user,
            rating__isnull=False,
        )
        .values_list("book_id", flat=True)
        .distinct()
    )

    # Get book IDs already fed to goblin
    fed_book_ids = set(GoblinFedBook.objects.filter(user=request.user).values_list("book_id", flat=True))

    # Calculate pending (rated but not fed)
    pending_book_ids = rated_book_ids - fed_book_ids

    if request.method == "POST" and pending_book_ids:
        # Feed one book to the goblin (oldest rated first)
        oldest_pending = (
            BookClubRating.objects.filter(
                rated_by_user=request.user,
                rating__isnull=False,
                book_id__in=pending_book_ids,
            )
            .order_by("created_at")
            .values_list("book_id", flat=True)
            .first()
        )
        if oldest_pending:
            GoblinFedBook.objects.get_or_create(user=request.user, book_id=oldest_pending)
            # Update counts after feeding
            fed_book_ids.add(oldest_pending)
            pending_book_ids.discard(oldest_pending)

        # For non-Datastar requests, redirect to refresh the page
        if not is_datastar:
            return redirect("pet_goblin")

    books_eaten_count = len(fed_book_ids)
    books_to_feed_count = len(pending_book_ids)

    # Get the next book to feed (oldest rated first)
    next_book_to_feed = None
    if pending_book_ids:
        oldest_rating = (
            BookClubRating.objects.filter(
                rated_by_user=request.user,
                rating__isnull=False,
                book_id__in=pending_book_ids,
            )
            .select_related("book")
            .order_by("created_at")
            .first()
        )
        if oldest_rating:
            next_book_to_feed = oldest_rating.book

    template = "core/_pet_goblin_content.html" if is_datastar else "core/pet_goblin.html"

    return TemplateResponse(
        request,
        template,
        {
            "goblin_profile": goblin_profile,
            "books_eaten_count": books_eaten_count,
            "books_to_feed_count": books_to_feed_count,
            "next_book_to_feed": next_book_to_feed,
            "goblin_message": _get_goblin_message(books_eaten_count, goblin_profile.name),
            "goblin_size_vh": _get_goblin_size(books_eaten_count),
        },
    )
