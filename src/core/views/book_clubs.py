"""Book club views and management."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import posthog

if TYPE_CHECKING:
    from uuid import UUID


from datetime import date, timedelta

from actstream import action
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.decorators import permission_required
from core.forms import (
    AddMemberForm,
    BookClubBylawsForm,
    BookClubCreateForm,
    BookClubMetadataForm,
    BookClubPictureForm,
    BookForm,
    BookNoteForm,
    BookRecommendationForm,
    CurrentBookProgressForm,
    DeleteBookClubConfirmForm,
    JoinBookClubForm,
    PreferencesConfigForm,
    UpdateMemberStatusForm,
    VotingPollsConfigForm,
    get_rating_form_class,
)
from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubMembership,
    BookClubPoll,
    BookClubRating,
    BookClubRotation,
    BookNote,
    BookRanking,
    BookRecommendation,
    Meeting,
    MeetingProposal,
    User,
    WrappedBannerDismissal,
    WrappedView,
)
from core.services.club_activity import club_actions
from core.services.wrapped import (
    can_open_wrapped,
    club_wrapped_today,
    default_wrapped_year,
    is_wrapped_season,
    is_wrapped_visible,
    wrapped_closes_on,
    wrapped_has_closed,
)
from core.services.wrapped_share import CARD_KINDS, render_card
from core.utils import process_profile_image
from core.views.navigation import resolve_back_navigation
from demo.guards import DemoIsolationError, check_can_add_member, check_can_join_book_club

logger = logging.getLogger("django")

# Earliest year a recap URL accepts; older years have no club history.
WRAPPED_FIRST_YEAR = 2000

# Back navigation mapping for book_detail_view
# Format: key -> (back_text_template, url_name, needs_book_club_id, url_fragment)
# {club_name} in back_text_template is replaced with the book club name
BOOK_DETAIL_BACK_NAVIGATION: dict[str, tuple[str, str, bool, str]] = {
    "history": ("Reading History", "book_club_books_list", True, ""),
    "meetings": ("{club_name}", "book_club_detail", True, "#meetings"),
    "meeting-history": ("Meeting History", "meeting_list", True, ""),
    "ranking": ("My Ranking", "user_ranking", True, ""),
    "global-ranking": ("My Global Ranking", "global_user_ranking", False, ""),
    "compare": ("Compare Books", "comparison", True, ""),
    "global-compare": ("Global Ranking", "global_comparison", False, ""),
    "overview": ("{club_name}", "book_club_detail", True, ""),
    "my-ratings": ("My Ratings", "user_ratings", False, ""),
    "current-book": ("{club_name}", "book_club_detail", True, "#overview"),
    "books": ("{club_name}", "book_club_detail", True, "#books"),
    "stats": ("Club Stats", "book_club_stats", True, ""),
}

if TYPE_CHECKING:
    from django.http import HttpRequest


def _build_full_page_context(
    request: HttpRequest,
    book_club: BookClub,
    membership: BookClubMembership,
) -> dict:
    """Build full context for book club detail page including all tabs."""
    context = book_club.get_detail_context(request, membership)
    context["members_count"] = len(context["members"])

    # PageGoblin Wrapped banner: December and January in the club's time zone, once the club finished a book
    # that year, unless this member hid it with its close button (#662)
    show_wrapped, wrapped_year = False, 0
    if is_wrapped_visible(request.user):
        club_today = club_wrapped_today(book_club)
        wrapped_year = default_wrapped_year(club_today)
        show_wrapped = (
            is_wrapped_season(club_today)
            and book_club.has_wrapped(wrapped_year)
            and book_club.id not in WrappedBannerDismissal.objects.dismissed_club_ids(request.user, wrapped_year)  # type: ignore[arg-type]
        )
    context["wrapped_year"] = wrapped_year if show_wrapped else None
    context["wrapped_closes_on"] = wrapped_closes_on(wrapped_year) if show_wrapped else None

    # Members tab context
    members = list(BookClubMembership.objects.for_book_club(book_club))
    active_rotation = book_club.get_active_rotation()
    context["in_rotation_count"] = _add_rotation_status_to_members(members, active_rotation)
    context["members"] = members
    context["add_member_form"] = AddMemberForm() if context.get("can_manage_members") else None
    context["status_choices"] = BookClubMembership.Status

    # Books tab context
    context["all_books"] = book_club.get_shelf_books()
    context["noted_book_ids"] = BookNote.objects.book_ids_with_notes(book_club, request.user)

    # Meetings tab context
    upcoming_meetings = (
        Meeting.objects.filter(book_club=book_club, meeting_at__gte=timezone.now())
        .select_related("book", "in_charge_user", "proposal")
        .prefetch_related("rsvps__user")
        .order_by("meeting_at")
    )
    upcoming_meetings = list(upcoming_meetings)
    for meeting in upcoming_meetings:
        meeting.my_rsvp = meeting.rsvp_for(request.user)  # type: ignore[attr-defined]
    context["upcoming_meetings"] = upcoming_meetings
    # Show OPEN/DRAFT proposals, plus CLOSED proposals that closed within the last week
    one_week_ago = timezone.now() - timedelta(days=7)
    proposals = (
        book_club.meeting_proposals.select_related("created_by")
        .filter(
            Q(status__in=[MeetingProposal.Status.OPEN, MeetingProposal.Status.DRAFT])
            | Q(status=MeetingProposal.Status.CLOSED, closes_at__gte=one_week_ago)
        )
        .order_by("-created_at")
    )
    context["proposals"] = proposals

    # Organizers can select the same books their role permits through the endpoint.
    if membership.is_admin or membership.is_manager:
        context["available_books"] = book_club.get_all_books().order_by("title")

    return context


def _handle_current_book_update(
    request: HttpRequest,
    book_club: BookClub,
    membership: BookClubMembership,
) -> TemplateResponse:
    """Handle PATCH request to update or clear current book."""
    username = str(request.user)

    # Require set_current_book permission (role-based check to avoid superuser bypass)
    if not (membership.is_admin or membership.is_manager):
        messages.error(request, "You don't have permission to change the current book.")
        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Parse JSON body (Datastar sends signals as JSON)
    try:
        data = json.loads(request.body)
        book_id = str(data.get("current_book", "")).strip()
    except json.JSONDecodeError, UnicodeDecodeError:
        messages.error(request, "Invalid request data.")
        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Clear current book if empty/null
    if not book_id or book_id.lower() == "null":
        if not book_club.current_book:
            messages.info(request, "No current book is set.")
        else:
            try:
                _, previous_book = book_club.clear_current_book(cleared_by_user=request.user)  # type: ignore[arg-type]
                if previous_book:
                    messages.success(request, f"Cleared current book (was '{previous_book.title}')")
            except PermissionError:
                messages.error(request, "You must be an admin to clear the current book.")

        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Set specified book as current
    logger.info("Setting current book to ID %s for book club %s by user %s", book_id, book_club.id, username)
    book = get_object_or_404(Book, id=book_id)

    # Check if already set to this book
    if book_club.current_book and book_club.current_book.id == book.id:
        messages.info(request, f"'{book.title}' is already the current book.")
        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)

    try:
        book_club.set_current_book(book=book, set_by_user=request.user, poll=None)  # type: ignore[arg-type]
        messages.success(request, f"Current book set to '{book.title}'")
    except PermissionError:
        messages.error(request, "You don't have permission to change the current book.")

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["GET", "POST", "PATCH"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_detail_view(
    request: HttpRequest, book_club_id: UUID
) -> HttpResponse | HttpResponseForbidden | TemplateResponse:
    """Render the unified book club detail page with all tabs or handle tab actions.

    GET: Shows all tabs (overview, members, books, meetings, admin) in a single page.
         Client-side Datastar handles tab visibility based on URL hash.
    POST: Add new member (admin only) - returns updated members tab content.
    PATCH: Updates the current_book field (requires admin permission).

    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Handle PATCH request
    if request.method == "PATCH":
        return _handle_current_book_update(request, book_club, membership)

    # Handle POST request - add member
    if request.method == "POST":
        # Only admins can add members (role-based check to avoid superuser bypass)
        if not membership.is_admin:
            return HttpResponseForbidden("Admin permission required")

        form = AddMemberForm(request.POST, book_club=book_club)
        if form.is_valid():
            user = form.cleaned_data["username"]
            # Check demo isolation - show "user not found" to avoid leaking user existence
            try:
                check_can_add_member(request.user, user, book_club)  # type: ignore[arg-type]
            except DemoIsolationError:
                form.add_error("username", f"User '{user.username}' does not exist.")
            else:
                book_club.add_member(user, added_by_user=request.user)  # type: ignore[arg-type]

                # Track member added
                with posthog.new_context():
                    posthog.identify_context(str(request.user.id))
                    posthog.capture(
                        "member_added",
                        properties={
                            "book_club_id": str(book_club.id),
                            "book_club_name": book_club.name,
                            "added_user_id": str(user.id),
                        },
                    )

                messages.success(request, f"{user.username} added to the book club!")

        # Return partial update for datastar
        context = _build_full_page_context(request, book_club, membership)
        context["add_member_form"] = form  # Override with submitted form to show errors
        context["active_tab"] = "members"
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Handle GET request - gather context for ALL tabs
    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_stats_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Render the book club statistics page.

    Shows member rating averages, suggester performance, and participation stats.
    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    club_stats = book_club.get_club_stats()
    user_ranking_by_suggester = book_club.get_user_ranking_by_suggester(request.user)  # type: ignore[arg-type]

    context = {
        "book_club": book_club,
        "club_stats": club_stats,
        "user_ranking_by_suggester": user_ranking_by_suggester,
    }
    return TemplateResponse(request, "core/book_club_stats.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_wrapped_redirect_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Send members to this season's recap: last year in January, this year otherwise."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    today = club_wrapped_today(book_club)
    year = default_wrapped_year(today)
    if not can_open_wrapped(request.user, year, today):
        return _wrapped_closed_response(request, book_club, year, today)
    return redirect("book_club_wrapped", book_club_id=book_club_id, year=year)


def _wrapped_closed_response(request: HttpRequest, book_club: BookClub, year: int, today: date) -> TemplateResponse:
    """A friendly "Wrapped is closed" page for a recap that has closed, else a 404 (#796).

    ``today`` is the club's date, so the page agrees with the club's banner (#743).
    """
    if year < WRAPPED_FIRST_YEAR or not wrapped_has_closed(request.user, year, today):
        raise Http404
    open_year = default_wrapped_year(today)
    context = {
        "book_club": book_club,
        "year": year,
        # In season, an old link: this season's recap is open, so say so rather than "see you in December"
        "open_year": open_year if is_wrapped_season(today) and book_club.has_wrapped(open_year) else None,
    }
    return TemplateResponse(request, "core/book_club_wrapped_closed.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_wrapped_view(request: HttpRequest, book_club_id: UUID, year: int) -> TemplateResponse:
    """Render PageGoblin Wrapped: the club's year in review as tap-through slides (#288)."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    today = club_wrapped_today(book_club)
    if not can_open_wrapped(request.user, year, today):
        return _wrapped_closed_response(request, book_club, year, today)
    if not WRAPPED_FIRST_YEAR <= year <= today.year:
        raise Http404
    wrapped = book_club.get_wrapped(year, viewer=request.user)  # type: ignore[arg-type]
    WrappedView.objects.record_view(book_club, request.user, year)  # type: ignore[arg-type]
    return TemplateResponse(request, "core/book_club_wrapped.html", {"book_club": book_club, "wrapped": wrapped})


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_wrapped_shares_view(request: HttpRequest, book_club_id: UUID, year: int) -> HttpResponse:
    """Count a tap on a Wrapped Share button, so the club can see who shared their year (#799)."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    today = club_wrapped_today(book_club)
    if not can_open_wrapped(request.user, year, today) or not WRAPPED_FIRST_YEAR <= year <= today.year:
        raise Http404
    WrappedView.objects.record_share(book_club, request.user, year)  # type: ignore[arg-type]
    return HttpResponse(status=204)


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_wrapped_banner_dismiss_view(request: HttpRequest, book_club_id: UUID, year: int) -> HttpResponse:
    """Hide this club's Wrapped banner for the season, for this member, from the banner's close button (#662)."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    WrappedBannerDismissal.objects.dismiss(book_club, request.user, year)  # type: ignore[arg-type]
    return HttpResponse(status=204)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_wrapped_share_view(request: HttpRequest, book_club_id: UUID, year: int, kind: str) -> HttpResponse:
    """Draw a shareable Wrapped picture (PNG, story-sized) for the club or for the viewer (#557)."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    today = club_wrapped_today(book_club)
    if kind not in CARD_KINDS or not can_open_wrapped(request.user, year, today):
        raise Http404
    if not WRAPPED_FIRST_YEAR <= year <= today.year:
        raise Http404
    wrapped = book_club.get_wrapped(year, viewer=request.user)  # type: ignore[arg-type]
    if not wrapped.has_data or (kind == "you" and wrapped.you is None):
        raise Http404
    name = wrapped.name_for(request.user)  # type: ignore[arg-type]
    response = HttpResponse(render_card(wrapped, kind, name), content_type="image/png")
    response["Content-Disposition"] = f'inline; filename="pagegoblin-wrapped-{year}-{kind}.png"'
    response["Cache-Control"] = "private, max-age=300"
    return response


def _apply_advanced_config(book_club: BookClub, cleaned_data: dict, admin_user: User) -> None:
    """Apply advanced configuration settings to a newly created book club.

    Args:
        book_club: The book club to configure.
        cleaned_data: Form cleaned data containing configuration values.
        admin_user: The admin user creating the book club.
    """
    # Handle club picture upload
    if cleaned_data.get("club_picture"):
        book_club.club_picture = cleaned_data["club_picture"]
        book_club.save(update_fields=["club_picture"])

    # Configuration fields to update (field_name, use_truthy_check)
    # use_truthy_check=True means we check if value is truthy (for strings/booleans)
    # use_truthy_check=False means we check if value is not None (for integers that can be 0)
    # Note: rotation_enabled is handled separately below
    config_fields = [
        ("voting_permission_type", True),
        ("voting_permission_x", False),
        ("voting_permission_y", False),
        ("poll_suggestor_type", True),
        ("poll_suggestor_x", False),
        ("restrict_voting_bad_standing", True),
        ("restrict_suggesting_bad_standing", True),
        ("rating_scale_type", True),
    ]

    config = book_club.configuration
    config_updated = False

    for field_name, use_truthy_check in config_fields:
        value = cleaned_data.get(field_name)
        should_update = bool(value) if use_truthy_check else value is not None
        if should_update:
            setattr(config, field_name, value)
            config_updated = True

    if config_updated:
        config.save()

    # Handle rotation_enabled specially - it needs to create the initial rotation
    if cleaned_data.get("rotation_enabled"):
        config.enable_rotation(enabled_by=admin_user)


@require_http_methods(["GET", "POST"])
@login_required
def book_club_create_view(request: HttpRequest) -> HttpResponse:
    """Render and handle the book club creation form.

    GET: Display the form
    POST: Create the book club, configuration, and make the user an admin member.
    """
    if request.method == "POST":
        form = BookClubCreateForm(request.POST)

        if form.is_valid():
            book_club = BookClub.objects.create_with_admin(
                name=form.cleaned_data["name"],
                admin_user=request.user,
            )

            # Track book club creation
            with posthog.new_context():
                posthog.identify_context(str(request.user.id))
                posthog.capture(
                    "book_club_created",
                    properties={
                        "book_club_id": str(book_club.id),
                        "book_club_name": book_club.name,
                    },
                )

            messages.success(request, f"Book club '{book_club.name}' created successfully!")
            return redirect("book_club_detail", book_club_id=book_club.id)

        return TemplateResponse(
            request,
            "core/book_club_create.html",
            {"form": form},
        )

    return TemplateResponse(
        request,
        "core/book_club_create.html",
        {"form": BookClubCreateForm()},
    )


@require_POST
@login_required
def join_book_club_view(request: HttpRequest) -> HttpResponse:
    """Handle joining a book club via shortcode.

    POST: Validate shortcode and add user as member
    """
    form = JoinBookClubForm(request.POST)

    if form.is_valid():
        shortcode = form.cleaned_data["shortcode"]
        book_club = get_object_or_404(BookClub, shortcode=shortcode)

        # Check if user is already a member
        if book_club.is_member(request.user):  # type: ignore[arg-type]
            messages.info(request, f"You're already a member of '{book_club.name}'!")
            return redirect("book_club_detail", book_club_id=book_club.id)

        # Check demo isolation
        check_can_join_book_club(request.user, book_club)  # type: ignore[arg-type]

        # Add user as a regular member (not admin)
        try:
            book_club.add_member(
                user=request.user,  # type: ignore[arg-type]
                added_by_user=request.user,  # type: ignore[arg-type]
            )

            # Track book club joined
            with posthog.new_context():
                posthog.identify_context(str(request.user.id))
                posthog.capture(
                    "book_club_joined",
                    properties={
                        "book_club_id": str(book_club.id),
                        "book_club_name": book_club.name,
                        "join_method": "shortcode",
                    },
                )

            messages.success(request, f"You've joined '{book_club.name}'!")
            return redirect("book_club_detail", book_club_id=book_club.id)
        except ValueError as e:
            # This shouldn't happen since we check is_member above, but handle it anyway
            messages.error(request, str(e))
            return redirect("index")

    # Form is invalid - show error and redirect back
    for error_list in form.errors.values():
        for error in error_list:
            messages.error(request, str(error))

    return redirect("index")


@require_GET
def join_book_club_link_view(request: HttpRequest, shortcode: str) -> HttpResponse:
    """Handle one-click joining via shareable link.

    GET: Join book club via shortcode URL parameter

    If user is not authenticated, show them a landing page with book club info
    and a sign-in button. If authenticated, automatically join them.
    """
    # Normalize shortcode (uppercase, strip whitespace)
    shortcode = shortcode.strip().upper()

    # Lookup book club by shortcode
    book_club = get_object_or_404(BookClub, shortcode=shortcode)

    # If user is not authenticated, show them a landing page
    if not request.user.is_authenticated:
        return render(
            request,
            "core/join_book_club_link.html",
            {
                "book_club": book_club,
                "join_url": request.build_absolute_uri(),
            },
        )

    # Check if user is already a member
    if book_club.is_member(request.user):  # type: ignore[arg-type]
        messages.info(request, f"You're already a member of '{book_club.name}'!")
        return redirect("book_club_detail", book_club_id=book_club.id)

    # Check demo isolation
    check_can_join_book_club(request.user, book_club)  # type: ignore[arg-type]

    # Add user as a regular member (not admin)
    try:
        book_club.add_member(
            user=request.user,  # type: ignore[arg-type]
            added_by_user=request.user,  # type: ignore[arg-type]
        )

        # Track book club joined via link
        with posthog.new_context():
            posthog.identify_context(str(request.user.id))
            posthog.capture(
                "book_club_joined",
                properties={
                    "book_club_id": str(book_club.id),
                    "book_club_name": book_club.name,
                    "join_method": "shareable_link",
                },
            )

        messages.success(request, f"You've joined '{book_club.name}'!")
        return redirect("book_club_detail", book_club_id=book_club.id)
    except ValueError as e:
        # This shouldn't happen since we check is_member above, but handle it anyway
        messages.error(request, str(e))
        return redirect("index")


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_members", (BookClub, "id", "book_club_id"))
def grant_admin_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> TemplateResponse:
    """Handle granting admin privileges via datastar.

    Uses the membership_id from the URL to grant admin privileges.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)

        # Check if member is in good standing
        if member.status != BookClubMembership.Status.GOOD:
            messages.error(
                request,
                f"Cannot grant admin privileges to {member.user.username}. Member must be in good standing.",
            )
        elif member.grant_admin(granted_by_user=request.user):  # type: ignore[arg-type]
            messages.success(request, f"{member.user.username} is now an admin!")
        else:
            messages.info(request, f"{member.user.username} is already an admin.")
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # Render members tab with full context
    username = str(request.user)
    membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)
    context = _build_full_page_context(request, book_club, membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_members", (BookClub, "id", "book_club_id"))
def remove_admin_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> TemplateResponse:
    """Handle removing admin privileges via datastar.

    Uses the membership_id from the URL to remove admin privileges.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )
    requesting_user = membership.user

    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
        try:
            if member.remove_admin(requesting_user):
                messages.success(request, f"{member.user.username} is no longer an admin.")
            else:
                messages.info(request, f"{member.user.username} is not an admin.")
        except PermissionError as e:
            messages.error(request, str(e))
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # Refresh membership from database in case user removed their own admin status
    membership.refresh_from_db()

    # Render members tab with full context
    context = _build_full_page_context(request, book_club, membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_members", (BookClub, "id", "book_club_id"))
def make_manager_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> TemplateResponse | HttpResponse:
    """Handle promoting a member to manager via datastar.

    Uses the membership_id from the URL to set the manager role.
    Supports optional `next` query param to redirect instead of rendering.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)

        # Check if member is in good standing
        if member.status != BookClubMembership.Status.GOOD:
            messages.error(
                request,
                f"Cannot promote {member.user.username} to manager. Member must be in good standing.",
            )
        elif member.make_manager(changed_by_user=request.user):  # type: ignore[arg-type]
            messages.success(request, f"{member.user.username} is now a manager!")
        else:
            messages.info(request, f"{member.user.username} is already a manager.")
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # If next param provided, redirect there instead of rendering
    next_url = request.GET.get("next")
    if next_url:
        return redirect(next_url)

    # Render members tab with full context
    username = str(request.user)
    membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)
    context = _build_full_page_context(request, book_club, membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_members", (BookClub, "id", "book_club_id"))
def demote_to_member_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> TemplateResponse:
    """Handle demoting a manager/admin to member via datastar.

    Uses the membership_id from the URL to set the member role.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
        try:
            if member.demote_to_member(changed_by_user=request.user):  # type: ignore[arg-type]
                messages.success(request, f"{member.user.username} is now a member.")
            else:
                messages.info(request, f"{member.user.username} is already a member.")
        except PermissionError as e:
            messages.error(request, str(e))
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # Refresh membership from database in case user demoted themselves
    membership.refresh_from_db()

    # Render members tab with full context
    context = _build_full_page_context(request, book_club, membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_POST
@login_required
@permission_required("core.manage_members", (BookClub, "id", "book_club_id"))
def update_member_status_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> TemplateResponse:
    """Handle updating member status via datastar.

    Uses the membership_id from the URL and status from request body.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    form = UpdateMemberStatusForm(request.POST)

    if form.is_valid():
        status = form.cleaned_data["status"]

        try:
            member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
            if member.set_status(new_status=status, changed_by_user=request.user):  # type: ignore[arg-type]
                status_display = member.get_status_display()
                messages.success(request, f"{member.user.username}'s status updated to {status_display}.")
            else:
                messages.info(request, f"{member.user.username} already has that status.")
        except BookClubMembership.DoesNotExist:
            messages.error(request, "Member not found.")
        except ValueError as e:
            messages.error(request, str(e))
    else:
        # Form validation failed
        errors = form.errors.get("status")
        if errors:
            messages.error(request, str(errors[0]))
        else:
            messages.error(request, "Invalid status value.")

    # Render members tab with full context
    username = str(request.user)
    membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)
    context = _build_full_page_context(request, book_club, membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def remove_member_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> HttpResponse:
    """Handle removing a member from the book club via datastar.

    Uses the membership_id from the URL to remove the member.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    current_membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    # Role-based permission check - only admins can remove members
    if not current_membership.is_admin:
        return HttpResponseForbidden("Only admins can remove members from the book club.")

    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
        member_username = member.user.username
        try:
            member.remove_from_book_club(removed_by_user=request.user)  # type: ignore[arg-type]
            messages.success(request, f"{member_username} has been removed from the book club.")
        except PermissionError as e:
            messages.error(request, str(e))
    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")

    # Render members tab with full context
    username = str(request.user)
    membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)
    context = _build_full_page_context(request, book_club, membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def leave_book_club_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Handle a member leaving the book club."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    try:
        membership.leave_book_club()

        # Track member leaving book club
        with posthog.new_context():
            posthog.identify_context(str(request.user.id))
            posthog.capture(
                "book_club_left",
                properties={
                    "book_club_id": str(book_club.id),
                    "book_club_name": book_club.name,
                },
            )

        messages.success(request, f"You have left {book_club.name}.")
        # TODO(harlig): this should go in the activity feed  # noqa: TD003
    except PermissionError as e:
        messages.error(request, str(e))
        # Re-render the page with error message
        username = str(request.user)
        membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)
        context = _build_full_page_context(request, book_club, membership)
        context["active_tab"] = "members"
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # Redirect to home page (converted to Datastar redirect by middleware)
    return redirect("index")


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.manage_club_settings", (BookClub, "id", "book_club_id"))
def delete_book_club_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Handle deleting a book club with typed confirmation.

    Only admins can delete the book club. This is a permanent, irreversible action
    that cascades to all related objects (memberships, polls, meetings, etc.).
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    if request.method == "POST":
        form = DeleteBookClubConfirmForm(request.POST, book_club_name=book_club.name)
        if form.is_valid():
            club_name = book_club.name
            club_id = str(book_club.id)

            # Log activity BEFORE deletion (since cascade will delete everything)
            action.send(
                request.user,
                verb="deleted book club",
                action_object=book_club,
                description=f"Permanently deleted book club: {club_name}",
            )

            # Delete the book club (CASCADE handles all related objects)
            book_club.delete()

            # Track book club deletion
            with posthog.new_context():
                posthog.identify_context(str(request.user.id))
                posthog.capture(
                    "book_club_deleted",
                    properties={
                        "book_club_id": club_id,
                        "book_club_name": club_name,
                    },
                )

            messages.success(request, f"Book club '{club_name}' has been permanently deleted.")

            # Redirect to home page (converted to Datastar redirect by middleware)
            return redirect("index")
    else:
        form = DeleteBookClubConfirmForm(book_club_name=book_club.name)

    return TemplateResponse(
        request,
        "core/book_club_delete_confirm.html",
        {
            "book_club": book_club,
            "form": form,
        },
    )


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def current_book_progress_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Update reading progress for the current book.

    PATCH: Updates progress with 'progress' (integer 0-100) field.

    Returns overview content template for Datastar merging.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(BookClubMembership, user__username=username, book_club=book_club)

    if not book_club.current_book:
        messages.error(request, "No current book is set for this book club.")
    else:
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError, UnicodeDecodeError:
            messages.error(request, "Invalid request data.")
            data = {}

        form = CurrentBookProgressForm(data)
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, str(error))
        else:
            progress_value = form.cleaned_data.get("progress")
            if progress_value is not None:
                _rating, created, changed = BookClubRating.objects.create_or_update_progress(
                    book=book_club.current_book,
                    book_club=book_club,
                    user=request.user,  # type: ignore[arg-type]
                    progress_value=progress_value,
                )
                book_title = book_club.current_book.title
                if created or changed:
                    messages.success(request, f"Updated reading progress for '{book_title}' to {progress_value}%!")
                else:
                    messages.info(request, f"Your reading progress for '{book_title}' is already {progress_value}%")

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_books_list_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Render the full books list page for a book club.

    Shows all books that have been read with member ratings and meeting details.
    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Get reading history with ratings
    reading_history = book_club.get_reading_history()

    # Add user's rating for each book
    # No spoiler protection needed: all books in reading history are non-current
    for entry in reading_history:
        # Find user's rating record (if exists)
        user_rating_obj = next((r for r in entry["ratings"] if r["user"].id == request.user.id), None)
        # Extract the rating value (may be None for "didn't read")
        entry["user_rating"] = user_rating_obj["rating"] if user_rating_obj else None
        # Extract rating display with correct scale
        entry["user_rating_display"] = user_rating_obj["own_rating_display"] if user_rating_obj else None
        entry["user_rating_is_historical"] = bool(user_rating_obj and user_rating_obj["is_historical"])

    return TemplateResponse(
        request,
        "core/book_club_books_list.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "reading_history": reading_history,
            "noted_book_ids": BookNote.objects.book_ids_with_notes(book_club, request.user),
            "has_historical_ratings": any(entry["user_rating_is_historical"] for entry in reading_history),
        },
    )


def _recommendations_for(book_club: BookClub, book: Book, user: User) -> list[BookRecommendation]:
    """Load a club book's recommendations, each with the polls the viewer could suggest it in.

    Each recommendation gets ``suggest_targets``: one entry per poll still taking suggestions that
    the viewer can add a book to, saying whether the recommended book is already in that poll.

    Returns:
        The recommendations, newest first.
    """
    recommendations = list(
        BookRecommendation.objects.filter(book_club=book_club, source_book=book).select_related(
            "recommended_book", "recommended_by_user"
        )
    )
    suggest_polls: list[BookClubPoll] = []
    if recommendations:
        suggest_polls = [
            poll
            for poll in BookClubPoll.objects.filter(book_club=book_club).accepting_suggestions().with_options()
            if poll.can_user_add_option(user)
        ]
    for recommendation in recommendations:
        recommendation.suggest_targets = [  # type: ignore[attr-defined]
            {"poll": poll, "already_in_poll": recommendation.is_in_poll(poll)} for poll in suggest_polls
        ]
    return recommendations


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_detail_view(request: HttpRequest, book_club_id: UUID, book_id: UUID) -> TemplateResponse:
    """Render the book detail page showing all information about a specific book.

    Shows:
    - Book metadata (title, author, external URL)
    - Meeting history (all meetings where this book was discussed)
    - Rating statistics (average, distribution, all member ratings)
    - History: meetings, reading periods, and every poll the book was suggested in
    - Rating form if user hasn't rated

    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    book = get_object_or_404(Book, id=book_id)

    # Resolve back navigation from query param
    back_url, back_text = resolve_back_navigation(
        request, book_club, book_club_id, BOOK_DETAIL_BACK_NAVIGATION, "overview"
    )

    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Get all meetings for this book in this club
    meetings = (
        Meeting.objects.filter(
            book_club=book_club,
            book=book,
        )
        .select_related("in_charge_user")
        .order_by("-meeting_at")
    )

    # Get all ratings for this book in this club
    all_ratings = (
        BookClubRating.objects.filter(
            book_club=book_club,
            book=book,
        )
        .select_related("rated_by_user")
        .order_by(F("rating").desc(nulls_last=True), "-created_at")
    )

    # Get current scale from configuration
    config = book_club.get_configuration()
    current_scale = config.rating_scale_type if config else BookClubConfiguration.RatingScaleType.FIVE_STAR
    max_rating_value = 5 if current_scale == BookClubConfiguration.RatingScaleType.FIVE_STAR else 10

    # Members rate on different scales, so order by each rating converted to the club's scale,
    # highest first, with "didn't read" at the end (newest first within a tie)
    ratings_in_order = sorted(all_ratings, key=lambda r: r.created_at, reverse=True)
    ratings_in_order.sort(key=lambda r: (r.rating is None, -(r.normalize_rating(current_scale) or 0)))

    # Calculate average rating normalized to current scale
    ratings_with_values = [r for r in ratings_in_order if r.rating is not None]
    average_rating = None
    if ratings_with_values:
        normalized_ratings = [
            normalized for r in ratings_with_values if (normalized := r.normalize_rating(current_scale)) is not None
        ]
        average_rating = sum(normalized_ratings) / len(normalized_ratings)

    # Check if current user has rated
    user_rating = all_ratings.filter(rated_by_user=request.user).first()

    # Determine if user can see ratings (must have a rating record, even if null)
    user_has_rated = user_rating is not None

    # Check if this book can be rated (current book, has meeting, or recently current)
    is_ratable = book_club.can_rate_book(book)

    # Members without a rating can add a historical rating once the club has read the book
    can_rate_historically = not is_ratable and book_club.can_rate_book_historically(
        book,
        request.user,  # type: ignore[arg-type]
    )

    # Check configuration-based visibility (book closed or meeting occurred)
    config = book_club.get_configuration()
    config_allows_visibility = config.are_ratings_visible_for_book(book) if config else True

    # Determine if ratings are visible based on configuration and user status
    # - If config allows (book closed or meeting occurred), show ratings
    # - If show_ratings_before_closed is enabled AND user has rated, show ratings
    # - Otherwise hide ratings
    ratings_visible = config_allows_visibility or (
        config and config.show_ratings_before_closed and (user_has_rated or not is_ratable)
    )

    if ratings_visible:
        visible_all_ratings = ratings_in_order
        visible_average_rating = average_rating
        visible_ratings_count = len(ratings_with_values)
    else:
        # Hide ratings - spoiler protection
        visible_all_ratings = []
        visible_average_rating = None
        visible_ratings_count = 0

    # Every poll this book was suggested in (and any pick made without a poll), newest first
    suggestion_history = book_club.get_book_suggestion_history(book)

    # The form is on the member's scale: their personal scale if they picked one, else the club's
    # Provide the form when the book is current
    member_scale = request.user.get_rating_scale_for(book_club)  # type: ignore[union-attr]
    form_class = get_rating_form_class(member_scale)
    rate_form = None
    if is_ratable or can_rate_historically:
        # Prefill the edit form with the member's rating when it was made on this same scale (and words)
        initial = {}
        if user_rating is not None and user_rating.rating is not None and member_scale.matches(user_rating):
            initial["rating"] = int(user_rating.rating) if member_scale.is_custom else user_rating.rating
        rate_form = form_class(initial=initial)

    # Get user's ranking position for this book (if ranked)
    user_ranking = BookRanking.objects.filter(
        user=request.user,
        book_club=book_club,
        book=book,
    ).first()

    # The member's own private notes on this book (never anyone else's)
    note = BookNote.objects.note_for(book_club, book, membership.user)
    from_page = request.GET.get("from", "")

    # Get all times this book was current (closed periods only, newest first)
    book_history_entries = BookClubCurrentBookHistory.objects.filter(
        book_club=book_club,
        book=book,
        closed_at__isnull=False,
    ).order_by("-closed_at")

    # "If you liked this, try that" recommendations from members, newest first
    can_recommend = book_club.can_recommend_from(book)
    recommendations = _recommendations_for(book_club, book, membership.user) if can_recommend else []

    return TemplateResponse(
        request,
        "core/book_detail.html",
        {
            "book_club": book_club,
            "book": book,
            "can_recommend": can_recommend,
            "recommendations": recommendations,
            # Members can remove their own recommendations; admins can remove any
            "removable_recommendation_ids": {
                r.id for r in recommendations if membership.is_admin or r.recommended_by_user_id == request.user.pk
            },
            "recommend_form": BookRecommendationForm() if can_recommend else None,
            "recommendation_reason_max_length": BookRecommendation.REASON_MAX_LENGTH,
            "back_url": back_url,
            "back_text": back_text,
            "is_admin": membership.is_admin,
            "is_ratable": is_ratable,
            "can_rate_historically": can_rate_historically,
            "has_historical_ratings": any(r.is_historical for r in visible_all_ratings),
            "ratings_visible": ratings_visible,
            "meetings": meetings,
            "all_ratings": visible_all_ratings,
            "average_rating": visible_average_rating,
            "max_rating_value": max_rating_value,
            "club_scale": current_scale,
            "ratings_count": visible_ratings_count,
            "user_rating": user_rating,
            "user_has_rated": user_has_rated,
            "suggestion_history": suggestion_history,
            "rate_form": rate_form,
            "rating_scale_type": str(member_scale.kind),
            "rating_scale_token": member_scale.token,
            "user_ranking": user_ranking,
            "book_history_entries": book_history_entries,
            "note": note,
            "note_form": BookNoteForm(initial={"body": note.body if note else ""}),
            "from_page": from_page if from_page in BOOK_DETAIL_BACK_NAVIGATION else "",
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_note_view(request: HttpRequest, book_club_id: UUID, book_id: UUID) -> HttpResponse:
    """Save the requesting member's private notes on a club book.

    Notes always belong to request.user; there is no way to name another member, so a member can
    only ever write (and read) their own notes. Blank text clears the notes.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    book = get_object_or_404(Book, id=book_id)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    detail_url = reverse("book_detail", kwargs={"book_club_id": book_club.id, "book_id": book.id})
    from_page = request.POST.get("from", "")
    if from_page in BOOK_DETAIL_BACK_NAVIGATION:
        detail_url += f"?from={from_page}"

    form = BookNoteForm(request.POST)
    if not form.is_valid():
        messages.error(request, f"Notes can be at most {BookNote.MAX_LENGTH} characters, so they weren't saved.")
        return redirect(f"{detail_url}#my-notes")

    note = BookNote.objects.save_for(book_club, book, membership.user, form.cleaned_data["body"])
    messages.success(request, "Your notes are saved." if note else "Your notes are cleared.")
    return redirect(f"{detail_url}#my-notes")


def _redirect_to_referer_or_book_club(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Redirect to referer if available, otherwise to book club detail page."""
    referer = request.META.get("HTTP_REFERER")
    if referer:
        return redirect(referer)
    return redirect("book_club_detail", book_club_id=book_club_id)


def _handle_rating_delete(request: HttpRequest, book: Book, book_club: BookClub) -> None:
    """Handle DELETE request to remove a rating."""
    try:
        rating = BookClubRating.objects.get(
            book=book,
            book_club=book_club,
            rated_by_user=request.user,
        )
        action.send(
            request.user,
            verb="removed rating from",
            target=rating.book,
            action_object=book_club,
        )
        rating.delete()
        messages.success(request, f"Removed your rating for '{book.title}'")
    except BookClubRating.DoesNotExist:
        messages.info(request, "You haven't rated this book yet.")


def _rating_form_data(request: HttpRequest) -> dict | None:
    """Return the submitted rating data, or None if a PATCH body isn't valid JSON.

    The book page posts a regular form. The current book card sends a Datastar
    PATCH whose JSON body holds its signals (request.POST is empty for PATCH).
    """
    if request.method == "POST":
        return request.POST  # type: ignore[return-value]
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError, UnicodeDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _handle_rating_save(
    request: HttpRequest,
    book_club: BookClub,
    book: Book,
    *,
    is_historical: bool,
) -> None:
    """Validate the submitted rating, then create or update it and add a message."""
    data = _rating_form_data(request)
    if data is None:
        messages.error(request, "Invalid request data.")
        return

    # Rate on the member's scale: their personal scale if they picked one, else the club's. The current
    # book card (?view=overview) also keeps the scale of their existing rating, as the card shows it that way.
    existing_rating = None
    if request.GET.get("view") == "overview":
        existing_rating = BookClubRating.objects.filter(
            book=book, book_club=book_club, rated_by_user=request.user
        ).first()
    scale = request.user.get_rating_scale_for(book_club, existing_rating)  # type: ignore[union-attr]

    # Rating pages send the scale they were drawn on. If it changed since (words edited or another
    # scale picked in another tab), the number means something else now, so save nothing.
    sent_scale = data.get("scale") or None
    uses_personal_scale = request.user.rating_scale_preference != User.RatingScalePreference.CLUB  # type: ignore[union-attr]
    if (sent_scale is None and uses_personal_scale) or (sent_scale is not None and sent_scale != scale.token):
        messages.error(
            request,
            "Your rating scale changed, so nothing was saved. Please pick your rating again.",
        )
        return

    form = get_rating_form_class(scale)(data)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))
        return

    rating_value = form.cleaned_data["rating"]
    rating_scale = scale.kind
    max_val = scale.max_value

    # Create or update the rating, saved exactly as entered with the scale it was made on
    _rating, created, changed = BookClubRating.objects.create_or_update_rating(
        book=book,
        book_club=book_club,
        user=request.user,  # type: ignore[arg-type]
        rating_value=rating_value,
        rating_scale=scale.kind,
        is_historical=is_historical,
        custom_scale_version=scale.custom_version,
    )

    if created or changed:
        with posthog.new_context():
            posthog.identify_context(str(request.user.id))  # type: ignore[union-attr]
            posthog.capture(
                "book_rated",
                properties={
                    "book_club_id": str(book_club.id),
                    "book_club_name": book_club.name,
                    "book_id": str(book.id),
                    "book_title": book.title,
                    "rating": float(rating_value),
                    "max_rating": max_val,
                    "rating_scale": rating_scale,
                    "is_update": changed and not created,
                    "is_historical": is_historical,
                },
            )

    rating_display = scale.format_value(rating_value)
    if created:
        messages.success(request, f"Rated '{book.title}' {rating_display}!")
    elif changed:
        messages.success(request, f"Updated your rating for '{book.title}' to {rating_display}!")
    else:
        # Numbers keep the short form here ("already 4"); words read as themselves
        already = rating_display if scale.is_custom else rating_display.split("/", 1)[0]
        messages.info(request, f"Your rating for '{book.title}' is already {already}")


@require_http_methods(["POST", "PATCH", "DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def rate_book_view(request: HttpRequest, book_club_id: UUID, book_id: UUID) -> HttpResponse:
    """Rate a book, or remove your rating. The one endpoint for every rating control.

    Books can be rated while they are ratable. Once a book's rating window has
    closed, members without a rating can still add a historical rating for books
    the club has read; it is saved with is_historical set. Otherwise returns an error.

    POST: form data with 'rating' (the book page).
    PATCH: JSON body with 'rating' (the current book card, via Datastar).
    DELETE: removes the user's rating for this book.

    With ?view=overview the response is the book club page, so Datastar can
    update the current book card in place. Otherwise it redirects to the
    referring page or the book club page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    book = get_object_or_404(Book, id=book_id)

    # Check if the book can be rated, either in its regular window or as a historical rating
    is_historical = not book_club.can_rate_book(book)
    if is_historical and not book_club.can_rate_book_historically(book, request.user):  # type: ignore[arg-type]
        messages.error(request, f"'{book.title}' is no longer open for ratings.")
    elif request.method == "DELETE":
        _handle_rating_delete(request, book, book_club)
    else:
        _handle_rating_save(request, book_club, book, is_historical=is_historical)

    if request.GET.get("view") == "overview":
        membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)
        context = _build_full_page_context(request, book_club, membership)
        return TemplateResponse(request, "core/book_club_detail.html", context)
    return _redirect_to_referer_or_book_club(request, book_club_id)


def _redirect_to_book_recommendations(request: HttpRequest, book_club_id: UUID, book_id: UUID) -> HttpResponse:
    """Redirect back to the recommendations section of the club book's page.

    Keeps the page's back link by returning to the referring book page when it is a local URL.
    """
    book_url = reverse("book_detail", kwargs={"book_club_id": book_club_id, "book_id": book_id})
    referer = request.META.get("HTTP_REFERER", "")
    target = book_url
    if referer and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}):
        referer_path = urlsplit(referer)
        if referer_path.path == book_url:
            target = referer_path.path + (f"?{referer_path.query}" if referer_path.query else "")
    return redirect(f"{target}#recommendations")


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_recommendations_view(request: HttpRequest, book_club_id: UUID, book_id: UUID) -> HttpResponse:
    """Add an "if you liked this, try that" recommendation to a club book.

    Any member can recommend a book, picked with the Open Library search or typed in by hand,
    for a book the club has read (or is reading now). The recommendation records who made it.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    book = get_object_or_404(Book, id=book_id)
    get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    if not book_club.can_recommend_from(book):
        messages.error(request, f"The club hasn't read '{book.title}', so it can't get recommendations yet.")
        return _redirect_to_book_recommendations(request, book_club_id, book_id)

    form = BookRecommendationForm(
        request.POST,
        book_club=book_club,
        source_book=book,
        user=request.user,  # type: ignore[arg-type]
    )
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))
        return _redirect_to_book_recommendations(request, book_club_id, book_id)

    recommendation = BookRecommendation.objects.recommend(
        book_club=book_club,
        source_book=book,
        user=request.user,  # type: ignore[arg-type]
        book_data=form.cleaned_data,
        reason=form.cleaned_data.get("reason") or "",
    )
    messages.success(request, f"Recommended '{recommendation.recommended_book.title}' for readers of '{book.title}'.")
    return _redirect_to_book_recommendations(request, book_club_id, book_id)


@require_http_methods(["DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_recommendation_view(
    request: HttpRequest, book_club_id: UUID, book_id: UUID, recommendation_id: UUID
) -> HttpResponse:
    """Remove a recommendation. Its author and club admins can remove it."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    recommendation = get_object_or_404(
        BookRecommendation.objects.select_related("recommended_book"),
        id=recommendation_id,
        book_club=book_club,
        source_book_id=book_id,
    )
    if not recommendation.can_remove(request.user):  # type: ignore[arg-type]
        return HttpResponseForbidden("Only the member who made this recommendation or a club admin can remove it.")

    title = recommendation.recommended_book.title
    recommendation.remove()
    messages.success(request, f"Removed the recommendation for '{title}'.")
    return HttpResponse(status=204)


def _handle_picture_form_submission(request: HttpRequest, book_club: BookClub) -> HttpResponse | None:
    """Handle book club picture form submission.

    Args:
        request: The HTTP request containing form data.
        book_club: The book club to update.

    Returns:
        Redirect response if successful, None if validation failed.
    """
    form = BookClubPictureForm(request.POST, request.FILES)
    if form.is_valid():
        # Handle picture removal
        if form.cleaned_data.get("remove_club_picture"):
            if book_club.club_picture:
                book_club.club_picture.delete(save=False)
            book_club.club_picture = None
        # Handle picture upload
        elif form.cleaned_data.get("club_picture"):
            # Delete old picture if it exists
            if book_club.club_picture:
                book_club.club_picture.delete(save=False)

            # Process and save new picture
            processed_image = process_profile_image(form.cleaned_data["club_picture"])
            book_club.club_picture.save(
                processed_image.name or "club_picture.jpg",
                processed_image,
                save=False,
            )

        book_club.save()
        messages.success(request, "Book club picture updated successfully!")
        return redirect("book_club_config", book_club_id=book_club.id)

    return None


def _create_config_forms(
    book_club: BookClub, config: BookClubConfiguration
) -> tuple[BookClubMetadataForm, VotingPollsConfigForm, PreferencesConfigForm]:
    """Create configuration forms with initial data.

    Args:
        book_club: The book club being configured.
        config: The book club configuration.

    Returns:
        Tuple of (metadata_form, voting_polls_form, preferences_form) with initial data.
    """
    metadata_form = BookClubMetadataForm(initial={"name": book_club.name})
    voting_polls_form = VotingPollsConfigForm(
        initial={
            # Use str() to convert TextChoices enum values to their string values for template comparison
            "voting_permission_type": str(config.voting_permission_type) if config.voting_permission_type else "",
            "voting_permission_x": config.voting_permission_x,
            "voting_permission_y": config.voting_permission_y,
            "poll_suggestor_type": str(config.poll_suggestor_type) if config.poll_suggestor_type else "",
            "poll_suggestor_x": config.poll_suggestor_x,
            "restrict_voting_bad_standing": config.restrict_voting_bad_standing,
            "restrict_suggesting_bad_standing": config.restrict_suggesting_bad_standing,
            "allow_suggestion_notes": config.allow_suggestion_notes,
            "suggestor_permission_type": str(config.suggestor_permission_type)
            if config.suggestor_permission_type
            else "",
            "suggestor_permission_x": config.suggestor_permission_x,
            "suggestor_permission_y": config.suggestor_permission_y,
        }
    )
    preferences_form = PreferencesConfigForm(
        initial={
            "rotation_enabled": config.rotation_enabled,
            "rating_scale_type": str(config.rating_scale_type) if config.rating_scale_type else "",
            "show_ratings_before_closed": config.show_ratings_before_closed,
        }
    )
    return metadata_form, voting_polls_form, preferences_form


def _bylaws_form(book_club: BookClub) -> BookClubBylawsForm:
    """Create the bylaws form with the club's current bylaws.

    Args:
        book_club: The book club being configured.

    Returns:
        An unbound bylaws form showing the saved bylaws.
    """
    return BookClubBylawsForm(initial={"bylaws": book_club.bylaws})


def _handle_metadata_form_submission(request: HttpRequest, book_club: BookClub) -> HttpResponse | None:
    """Handle book club metadata form submission.

    Args:
        request: The HTTP request.
        book_club: The book club being configured.

    Returns:
        HttpResponse redirect if form is valid, None otherwise.
    """
    metadata_form = BookClubMetadataForm(request.POST)

    if metadata_form.is_valid():
        old_name = book_club.name
        new_name = metadata_form.cleaned_data["name"]

        # Only update and create activity if name actually changed
        if old_name != new_name:
            book_club.name = new_name
            book_club.save()

            # Log activity
            action.send(
                request.user,  # type: ignore[arg-type]
                verb=f'renamed book club "{new_name}" from "{old_name}"',
                action_object=book_club,
            )

            messages.success(request, f'Book club renamed to "{new_name}"!')
        else:
            messages.info(request, "No changes made to book club name.")

        return redirect("book_club_config", book_club_id=book_club.id)

    return None


def _handle_bylaws_form_submission(request: HttpRequest, book_club: BookClub) -> HttpResponse | None:
    """Handle book club bylaws form submission.

    Args:
        request: The HTTP request.
        book_club: The book club being configured.

    Returns:
        HttpResponse redirect if form is valid, None otherwise.
    """
    bylaws_form = BookClubBylawsForm(request.POST)

    if bylaws_form.is_valid():
        new_bylaws = bylaws_form.cleaned_data["bylaws"]
        old_bylaws = book_club.bylaws
        if new_bylaws != old_bylaws:
            book_club.bylaws = new_bylaws
            book_club.save(update_fields=["bylaws", "updated_at"])

            # Log activity so members can see when the rules change
            if not new_bylaws:
                verb = "removed the club bylaws"
            elif not old_bylaws:
                verb = "added club bylaws"
            else:
                verb = "updated the club bylaws"
            action.send(request.user, verb=verb, action_object=book_club)  # type: ignore[arg-type]

            messages.success(request, "Bylaws updated!" if new_bylaws else "Bylaws removed.")
        else:
            messages.info(request, "No changes made to bylaws.")
        return redirect("book_club_config", book_club_id=book_club.id)

    return None


def _handle_voting_polls_form_submission(
    request: HttpRequest, book_club: BookClub, config: BookClubConfiguration
) -> HttpResponse | None:
    """Handle voting and polls configuration form submission.

    Args:
        request: The HTTP request.
        book_club: The book club being configured.
        config: The book club configuration.

    Returns:
        HttpResponse redirect if form is valid, None otherwise.
    """
    voting_polls_form = VotingPollsConfigForm(request.POST)

    if voting_polls_form.is_valid():
        # Update the configuration
        config.voting_permission_type = voting_polls_form.cleaned_data["voting_permission_type"]
        config.voting_permission_x = voting_polls_form.cleaned_data.get("voting_permission_x")
        config.voting_permission_y = voting_polls_form.cleaned_data.get("voting_permission_y")
        config.poll_suggestor_type = voting_polls_form.cleaned_data["poll_suggestor_type"]
        config.poll_suggestor_x = voting_polls_form.cleaned_data.get("poll_suggestor_x")
        config.restrict_voting_bad_standing = voting_polls_form.cleaned_data.get("restrict_voting_bad_standing", False)
        config.restrict_suggesting_bad_standing = voting_polls_form.cleaned_data.get(
            "restrict_suggesting_bad_standing", False
        )
        config.allow_suggestion_notes = voting_polls_form.cleaned_data.get("allow_suggestion_notes", False)
        config.suggestor_permission_type = voting_polls_form.cleaned_data["suggestor_permission_type"]
        config.suggestor_permission_x = voting_polls_form.cleaned_data.get("suggestor_permission_x")
        config.suggestor_permission_y = voting_polls_form.cleaned_data.get("suggestor_permission_y")

        # Clear X and Y if not using read_x_of_y or current_and_x_of_y type
        if config.voting_permission_type not in [
            BookClubConfiguration.VotingPermissionType.READ_X_OF_Y,
            BookClubConfiguration.VotingPermissionType.CURRENT_AND_X_OF_Y,
        ]:
            config.voting_permission_x = None
            config.voting_permission_y = None

        # Clear X if not using pick_x type
        if config.poll_suggestor_type != BookClubConfiguration.PollSuggesterType.PICK_X:
            config.poll_suggestor_x = None

        # Clear X and Y if not using read_x_of_y or current_and_x_of_y type for suggester permissions
        if config.suggestor_permission_type not in [
            BookClubConfiguration.SuggesterPermissionType.READ_X_OF_Y,
            BookClubConfiguration.SuggesterPermissionType.CURRENT_AND_X_OF_Y,
        ]:
            config.suggestor_permission_x = None
            config.suggestor_permission_y = None

        config.save()
        messages.success(request, "Voting and polls configuration updated successfully!")
        return redirect("book_club_config", book_club_id=book_club.id)

    return None


def _handle_preferences_form_submission(
    request: HttpRequest, book_club: BookClub, config: BookClubConfiguration
) -> HttpResponse | None:
    """Handle preferences configuration form submission.

    Args:
        request: The HTTP request.
        book_club: The book club being configured.
        config: The book club configuration.

    Returns:
        HttpResponse redirect if form is valid, None otherwise.
    """
    preferences_form = PreferencesConfigForm(request.POST)

    if preferences_form.is_valid():
        rotation_enabled = preferences_form.cleaned_data.get("rotation_enabled", False)
        config.rating_scale_type = preferences_form.cleaned_data["rating_scale_type"]
        config.show_ratings_before_closed = preferences_form.cleaned_data.get("show_ratings_before_closed", False)

        # Handle rotation enable/disable
        if rotation_enabled and not config.rotation_enabled:
            # Enabling rotation for the first time
            config.enable_rotation(enabled_by=request.user)  # type: ignore[arg-type]
        elif not rotation_enabled and config.rotation_enabled:
            # Disabling rotation
            config.disable_rotation(disabled_by=request.user)  # type: ignore[arg-type]

        config.save()
        messages.success(request, "Preferences updated successfully!")
        return redirect("book_club_config", book_club_id=book_club.id)

    return None


def _handle_config_post(
    request: HttpRequest, book_club: BookClub, config: BookClubConfiguration
) -> (
    HttpResponse
    | tuple[BookClubMetadataForm, BookClubPictureForm, VotingPollsConfigForm, PreferencesConfigForm, BookClubBylawsForm]
):
    """Handle POST requests for book club configuration.

    Args:
        request: The HTTP request.
        book_club: The book club being configured.
        config: The book club configuration.

    Returns:
        HttpResponse redirect if form is valid, or tuple of forms if validation failed.
        The submitted form comes back bound so its errors show; the others show saved values.
    """
    metadata_form, voting_polls_form, preferences_form = _create_config_forms(book_club, config)
    picture_form = BookClubPictureForm()
    bylaws_form = _bylaws_form(book_club)
    response = None

    if "save_metadata" in request.POST:
        response = _handle_metadata_form_submission(request, book_club)
        metadata_form = BookClubMetadataForm(request.POST)
    elif "save_picture" in request.POST:
        response = _handle_picture_form_submission(request, book_club)
        picture_form = BookClubPictureForm(request.POST, request.FILES)
    elif "save_voting_polls" in request.POST:
        response = _handle_voting_polls_form_submission(request, book_club, config)
        voting_polls_form = VotingPollsConfigForm(request.POST)
    elif "save_preferences" in request.POST:
        response = _handle_preferences_form_submission(request, book_club, config)
        preferences_form = PreferencesConfigForm(request.POST)
    elif "save_bylaws" in request.POST:
        response = _handle_bylaws_form_submission(request, book_club)
        bylaws_form = BookClubBylawsForm(request.POST)

    return response or (metadata_form, picture_form, voting_polls_form, preferences_form, bylaws_form)


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_config_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse | HttpResponse:
    """View for configuring book club metadata, picture, and voting permissions.

    GET: Display the configuration forms with current settings.
    POST: Update the metadata, picture, or configuration with new settings.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)
    can_manage = membership.is_admin  # Role-based check to avoid superuser bypass

    # Only admins can modify settings
    if request.method == "POST" and not can_manage:
        messages.error(request, "You don't have permission to modify book club settings.")
        return redirect("book_club_config", book_club_id=book_club.id)

    config = book_club.get_configuration()

    if not config:
        config = BookClubConfiguration.objects.create(book_club=book_club)

    if request.method == "POST":
        result = _handle_config_post(request, book_club, config)
        if isinstance(result, HttpResponse):
            if not request.headers.get("datastar-request"):
                return result
            # Render feedback with the patch: redirect conversion can discard message cookies.
            metadata_form, voting_polls_form, preferences_form = _create_config_forms(book_club, config)
            picture_form = BookClubPictureForm()
            bylaws_form = _bylaws_form(book_club)
        else:
            metadata_form, picture_form, voting_polls_form, preferences_form, bylaws_form = result
    else:
        metadata_form, voting_polls_form, preferences_form = _create_config_forms(book_club, config)
        picture_form = BookClubPictureForm()
        bylaws_form = _bylaws_form(book_club)

    return TemplateResponse(
        request,
        "core/book_club_config.html",
        {
            "book_club": book_club,
            "can_manage": can_manage,
            "metadata_form": metadata_form,
            "picture_form": picture_form,
            "bylaws_form": bylaws_form,
            "voting_polls_form": voting_polls_form,
            "preferences_form": preferences_form,
            "config": config,
            # Keep settings feedback in the task, rather than an expiring toast.
            "settings_messages": list(messages.get_messages(request)),
            "messages": [],
        },
    )


@require_POST
@login_required
@permission_required("core.set_current_book", (BookClub, "id", "book_club_id"))
def rotation_remove_member_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> HttpResponse:
    """Remove a member from the active book club rotation.

    Requires admin permission. Redirects back to book club detail page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, id=membership_id, book_club=book_club)

    # Get the active rotation
    active_rotation = book_club.get_active_rotation()
    if not active_rotation:
        messages.error(request, "No active rotation found.")
        return redirect("book_club_detail", book_club_id=book_club_id)

    try:
        active_rotation.remove_member(membership, removed_by=request.user)  # type: ignore[arg-type]
        messages.success(request, f"Removed {membership.user.username} from the rotation.")
    except (ValueError, PermissionError) as e:
        messages.error(request, str(e))

    return redirect("book_club_detail", book_club_id=book_club_id)


@require_POST
@login_required
@permission_required("core.set_current_book", (BookClub, "id", "book_club_id"))
def rotation_reset_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Reset the book club rotation.

    Ends the current rotation and starts a new one with all members in-rotation.
    Requires admin permission. Redirects back to book club detail page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    try:
        new_rotation = book_club.reset_rotation(performed_by=request.user)  # type: ignore[arg-type]
        messages.success(request, f"Rotation reset successfully! Starting Rotation #{new_rotation.rotation_number}.")
    except (ValueError, PermissionError) as e:
        messages.error(request, str(e))

    return redirect("book_club_detail", book_club_id=book_club_id)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.set_current_book", (BookClub, "id", "book_club_id"))
def rotation_membership_update_view(request: HttpRequest, book_club_id: UUID, membership_id: UUID) -> TemplateResponse:
    """Update a member's rotation status to explicit in_rotation state.

    Requires admin permission. Expects JSON body with {"in_rotation": true/false}.
    Returns full members tab for datastar merging.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, id=membership_id, book_club=book_club)
    current_user_membership = get_object_or_404(
        BookClubMembership,
        user=request.user,
        book_club=book_club,
    )

    # Parse JSON body
    try:
        data = json.loads(request.body)
        in_rotation = data.get("in_rotation")

        if in_rotation is None:
            messages.error(request, "Missing 'in_rotation' field in request body.")
        elif not isinstance(in_rotation, bool):
            messages.error(request, "'in_rotation' must be a boolean value.")
        else:
            # Get the active rotation
            active_rotation = book_club.get_active_rotation()
            if not active_rotation:
                messages.error(request, "No active rotation found.")
            else:
                try:
                    # Get current rotation membership state
                    rotation_membership = active_rotation.rotation_memberships.filter(membership=membership).first()
                    current_state = rotation_membership.is_in_rotation if rotation_membership else False

                    # Update to desired state (idempotent)
                    if in_rotation and not current_state:
                        active_rotation.add_member_to_rotation(membership, added_by=request.user)  # type: ignore[arg-type]
                    elif not in_rotation and current_state:
                        active_rotation.remove_member(membership, removed_by=request.user)  # type: ignore[arg-type]
                    # else: already in desired state, no-op
                except (ValueError, PermissionError) as e:
                    messages.error(request, str(e))

    except json.JSONDecodeError:
        messages.error(request, "Invalid JSON in request body.")

    # Return full members tab view for datastar merging
    context = _build_full_page_context(request, book_club, current_user_membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


def _add_rotation_status_to_members(members: list[BookClubMembership], active_rotation: BookClubRotation | None) -> int:
    """Add rotation status to member objects and return count of in-rotation members.

    Args:
        members: List of BookClubMembership objects to annotate.
        active_rotation: The active rotation, if any.

    Returns:
        Number of members currently in rotation.
    """
    if not active_rotation:
        for member in members:
            member.is_in_rotation = False
        return 0

    # Get rotation memberships
    rotation_memberships = {
        rm.membership_id: rm for rm in active_rotation.rotation_memberships.all().select_related("membership")
    }

    in_rotation_count = 0
    for member in members:
        rotation_membership = rotation_memberships.get(member.id)
        member.is_in_rotation = rotation_membership.is_in_rotation if rotation_membership else False
        if member.is_in_rotation:
            in_rotation_count += 1

    return in_rotation_count


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_members_view(request: HttpRequest, book_club_id: UUID) -> HttpResponseForbidden | TemplateResponse:
    """Handle Members tab with full management interface.

    GET: Display members list with management UI for admins
    POST: Add new member (admin only)
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )
    # Role-based check to avoid superuser bypass
    can_manage_members = membership.is_admin

    if request.method == "POST":
        # Only admins can manage members
        if not can_manage_members:
            return HttpResponseForbidden("Admin permission required")

        # Add member logic (from add_member_view)
        form = AddMemberForm(request.POST, book_club=book_club)
        if form.is_valid():
            user = form.cleaned_data["username"]
            # Check demo isolation - show "user not found" to avoid leaking user existence
            try:
                check_can_add_member(request.user, user, book_club)  # type: ignore[arg-type]
            except DemoIsolationError:
                form.add_error("username", f"User '{user.username}' does not exist.")
            else:
                book_club.add_member(user, added_by_user=request.user)  # type: ignore[arg-type]

                # Track member added
                with posthog.new_context():
                    posthog.identify_context(str(request.user.id))
                    posthog.capture(
                        "member_added",
                        properties={
                            "book_club_id": str(book_club.id),
                            "book_club_name": book_club.name,
                            "added_user_id": str(user.id),
                        },
                    )

                messages.success(request, f"{user.username} added to the book club!")

        # Return partial update for datastar
        context = _build_full_page_context(request, book_club, membership)
        context["active_tab"] = "members"
        context["add_member_form"] = form  # Override with submitted form to show errors
        return TemplateResponse(request, "core/book_club_detail.html", context)

    # GET request - show members tab
    context = _build_full_page_context(request, book_club, membership)
    context["active_tab"] = "members"

    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.set_current_book", (BookClub, "id", "book_club_id"))
def book_add_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Handle adding a book directly to the club library and setting it as current."""
    book_club = get_object_or_404(BookClub, id=book_club_id)

    if request.method == "POST":
        form = BookForm(request.POST, book_club=book_club)
        if form.is_valid():
            book = Book.objects.create(
                title=form.cleaned_data["title"],
                author=form.cleaned_data["author"],
                url=form.cleaned_data["url"],
                open_library_key=form.cleaned_data.get("open_library_key") or "",
                cover_id=form.cleaned_data.get("cover_id"),
                page_count=form.cleaned_data.get("page_count"),
                first_publish_year=form.cleaned_data.get("first_publish_year"),
            )
            # Set the book as the current book (creates history entry automatically)
            if not isinstance(request.user, User):
                return redirect("login")
            book_club.set_current_book(
                book=book,
                set_by_user=request.user,
                poll=None,
            )
            messages.success(request, f"'{book.title}' has been added and set as the current book.")
            return redirect("book_club_detail", book_club_id=book_club.id)
    else:
        form = BookForm(book_club=book_club)

    return TemplateResponse(
        request,
        "core/book_add.html",
        {
            "book_club": book_club,
            "form": form,
            "book_pending_rating_closure": book_club.get_book_pending_rating_closure(),
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_books_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Render the Books tab of the book club detail page."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_meetings_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Render the Meetings tab of the book club detail page."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)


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
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def activity_list_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Render the full activity list page with numbered pagination.

    Admins see the full log, housekeeping included. Everyone else sees the member moments.

    GET: Returns full page with paginated activities.
         Accepts ?page=N query param for page navigation.
         When fetched via Datastar, returns partial HTML fragment for merging.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    page_number = request.GET.get("page", 1)

    show_full_log = book_club.is_admin(request.user)  # type: ignore[arg-type]
    activities_qs = club_actions(book_club, members_only=not show_full_log)

    paginator = Paginator(activities_qs, ACTIVITIES_PER_PAGE)
    page_obj = paginator.get_page(page_number)
    page_numbers = get_visible_page_numbers(page_obj.number, paginator.num_pages)

    context = {
        "book_club": book_club,
        "activities": page_obj.object_list,
        "page_obj": page_obj,
        "page_numbers": page_numbers,
        "show_full_log": show_full_log,
    }

    if request.headers.get("datastar-request"):
        return TemplateResponse(request, "core/_activity_list_partial.html", context)
    return TemplateResponse(request, "core/book_club_activity_list.html", context)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_admin_view(request: HttpRequest, book_club_id: UUID) -> HttpResponseForbidden | TemplateResponse:
    """Render the Admin tab of the book club detail page.

    Admin-only tab for managing current book selection and rotation management.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Admin tab is only for actual admins
    if not membership.is_admin:
        return HttpResponseForbidden("Admin permission required")

    context = _build_full_page_context(request, book_club, membership)
    return TemplateResponse(request, "core/book_club_detail.html", context)
