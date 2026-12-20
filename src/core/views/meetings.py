"""Meeting proposal views for when2meet-style scheduling."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from datetime import time as dt_time
from typing import TYPE_CHECKING

import posthog

if TYPE_CHECKING:
    from uuid import UUID

from asgiref.sync import sync_to_async
from datastar_py.django import ServerSentEventGenerator as SSE
from datastar_py.django import datastar_response, read_signals
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.decorators import permission_required
from core.forms import (
    MeetingEditForm,
    MeetingForm,
    MeetingPlaceRatingForm,
    MeetingProposalEditForm,
    MeetingProposalForm,
)
from core.models import (
    Book,
    BookClub,
    BookClubMembership,
    BookNote,
    Meeting,
    MeetingAvailability,
    MeetingPlaceRating,
    MeetingProposal,
    MeetingRSVP,
    User,
)
from core.notifications import NotificationType, notify_book_club
from core.views.navigation import resolve_back_navigation

logger = logging.getLogger("django")

# Back navigation mapping for meeting_proposal_detail_view
# Format: key -> (back_text_template, url_name, needs_book_club_id, url_fragment)
MEETING_PROPOSAL_DETAIL_BACK_NAVIGATION: dict[str, tuple[str, str, bool, str]] = {
    "overview": ("{club_name}", "book_club_detail", True, ""),
    "meetings": ("{club_name}", "book_club_detail", True, "#meetings"),
    "history": ("Proposal History", "meeting_proposal_list", True, ""),
}

# Back navigation mapping for meeting_detail_view: Meeting History rows link with ?from=history
MEETING_DETAIL_BACK_NAVIGATION: dict[str, tuple[str, str, bool, str]] = {
    "meetings": ("{club_name}", "book_club_detail", True, "#meetings"),
    "history": ("Meeting History", "meeting_list", True, ""),
}

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from uuid import UUID

    from datastar_py.sse import DatastarEvent
    from django.http import HttpRequest


def can_manage_meetings(request: HttpRequest, book_club: BookClub) -> bool:
    """Check if the current user can manage meetings for the book club.

    This returns True for both Admins and Managers (role-based check to avoid superuser bypass).

    Args:
        request: The HTTP request.
        book_club: The book club to check.

    Returns:
        True if the user can manage meetings, False otherwise.
    """
    if not isinstance(request.user, User):
        return False
    try:
        membership = BookClubMembership.objects.get(user=request.user, book_club=book_club)
    except BookClubMembership.DoesNotExist:
        return False
    else:
        return membership.is_admin or membership.is_manager


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_proposal_list_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Render the meeting proposal history page.

    Shows past meeting proposals (scheduled or canceled) for a book club.
    Only book club members can view this page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Get completed/closed proposals (scheduled, canceled, or closed), ordered by most recent first
    proposals = (
        book_club.meeting_proposals.select_related("meeting")
        .filter(
            status__in=[
                MeetingProposal.Status.SCHEDULED,
                MeetingProposal.Status.CANCELLED,
                MeetingProposal.Status.CLOSED,
            ]
        )
        .order_by("-created_at")
    )

    return TemplateResponse(
        request,
        "core/meetings/meeting_proposal_list.html",
        {
            "book_club": book_club,
            "proposals": proposals,
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_list_view(request: HttpRequest, book_club_id: UUID) -> TemplateResponse:
    """Render the meeting history page: one short row per past meeting, then the club's favorite places.

    Each row links to the meeting's page, where members rate the place. Rows show the viewer's own
    place rating (never anyone else's). Only book club members can view this page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Get past meetings only, ordered by most recent first
    meetings = (
        Meeting.objects.filter(book_club=book_club, meeting_at__lt=timezone.now())
        .select_related("book")
        .order_by("-meeting_at")
    )

    place_ratings = MeetingPlaceRating.objects.ratings_by_meeting(request.user, meetings)
    for meeting in meetings:
        meeting.user_place_rating = place_ratings.get(meeting.id)

    return TemplateResponse(
        request,
        "core/meetings/meeting_list.html",
        {
            "book_club": book_club,
            "meetings": meetings,
            "club_places": MeetingPlaceRating.objects.club_places(book_club, request.user),
        },
    )


@require_http_methods(["POST", "DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_place_rating_view(request: HttpRequest, book_club_id: UUID, meeting_id: UUID) -> HttpResponse:
    """Save or remove the member's 1-5 star rating of where a past meeting was held.

    POST saves the rating; posting again changes it. DELETE removes the member's own rating.
    Only meetings that have happened and have a location can be rated. Both return to the
    meeting's page, where the rating form lives; ``from=history`` keeps its back link to Meeting History.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    meeting = get_object_or_404(Meeting, id=meeting_id, book_club=book_club)
    meeting_url = reverse("meeting_detail", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})
    query = "?from=history" if request.POST.get("from") == "history" else ""
    done_url = f"{meeting_url}{query}#place-rating"

    if request.method == "DELETE":
        deleted, _ = MeetingPlaceRating.objects.filter(meeting=meeting, user=request.user).delete()
        if deleted:
            messages.success(request, f"Removed your rating of {meeting.meeting_location}.")
        else:
            messages.info(request, "You haven't rated this place.")
        return redirect(done_url)

    if not meeting.can_rate_place:
        messages.error(request, "You can rate a meeting's place once the meeting has happened.")
        return redirect(done_url)

    form = MeetingPlaceRatingForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Pick 1 to 5 stars to rate this place.")
        retry_query = f"{query}&rate=1" if query else "?rate=1"
        return redirect(f"{meeting_url}{retry_query}#place-rating")

    rating = form.cleaned_data["rating"]
    MeetingPlaceRating.objects.update_or_create(
        meeting=meeting,
        user=request.user,
        defaults={"rating": rating},
    )
    messages.success(request, f"You rated {meeting.meeting_location} {rating} star{'s' if rating != 1 else ''}.")
    return redirect(done_url)


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.manage_meetings", (BookClub, "id", "book_club_id"))
def meeting_create_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Handle creating a meeting directly without a proposal."""
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    if request.method == "POST":
        form = MeetingForm(book_club, request.POST)
        if form.is_valid():
            scheduler_timezone = (
                request.COOKIES.get("django_timezone") or request.session.get("django_timezone") or "UTC"
            )
            meeting = Meeting.objects.create(
                book_club=book_club,
                in_charge_user=membership.user,
                book=form.cleaned_data["book"],
                meeting_at=form.cleaned_data["meeting_at"],
                meeting_location=form.cleaned_data["meeting_location"],
                timezone=scheduler_timezone,
                proposal=None,  # Direct meeting, no proposal
            )
            meeting.log_scheduled(membership.user)

            # Send push notification about scheduled meeting
            notify_book_club(
                book_club,
                NotificationType.MEETING_SCHEDULED,
                {"meeting": meeting, "book_club": book_club},
                exclude_users=[membership.user],
            )

            messages.success(request, f"Meeting scheduled for {meeting.meeting_at.strftime('%B %d, %Y at %I:%M %p')}.")
            return redirect("book_club_detail", book_club_id=book_club.id)
    else:
        form = MeetingForm(book_club)

    return TemplateResponse(
        request,
        "core/meetings/meeting_create.html",
        {
            "book_club": book_club,
            "form": form,
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_detail_view(request: HttpRequest, book_club_id: UUID, meeting_id: UUID) -> HttpResponse:
    """Show a meeting's details to any member.

    Admins and managers also get a gear link to the meeting's edit page, where editing and cancelling live.
    ``?from=history`` points the back link at Meeting History; ``?rate=1`` opens the place-rating form.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    back_url, back_text = resolve_back_navigation(
        request, book_club, book_club_id, MEETING_DETAIL_BACK_NAVIGATION, "meetings"
    )
    meeting = get_object_or_404(
        Meeting.objects.select_related("book", "in_charge_user").prefetch_related("rsvps__user"),
        id=meeting_id,
        book_club=book_club,
    )
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)
    meeting.my_rsvp = meeting.rsvp_for(membership.user)  # type: ignore[attr-defined]

    return TemplateResponse(
        request,
        "core/meetings/meeting_detail.html",
        {
            "book_club": book_club,
            "meeting": meeting,
            "can_manage": membership.is_admin or membership.is_manager,
            "my_book_note": BookNote.objects.note_for(book_club, meeting.book, membership.user),
            "place_summary": MeetingPlaceRating.objects.summaries_for_meetings(
                book_club, membership.user, [meeting]
            ).get(meeting.pk),
            "open_place_rating": request.GET.get("rate") == "1",
            "star_choices": range(1, 6),
            "back_url": back_url,
            "back_text": back_text,
            "from_history": request.GET.get("from") == "history",
        },
    )


@require_http_methods(["GET", "POST", "DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_edit_view(request: HttpRequest, book_club_id: UUID, meeting_id: UUID) -> HttpResponse:
    """Edit or cancel a meeting (admins and managers only).

    GET: Shows the edit form and the cancel button.
    POST: Updates the meeting and goes back to its page.
    DELETE: Cancels (deletes) the meeting and goes to the club's Meetings tab.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    meeting = get_object_or_404(Meeting.objects.select_related("book"), id=meeting_id, book_club=book_club)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)
    can_manage = membership.is_admin or membership.is_manager

    if request.method == "DELETE":
        if not can_manage:
            return HttpResponse("Forbidden", status=403)

        # Capture meeting info before deletion for notification. The message is formatted in the
        # meeting's own timezone by the notification layer, so pass the raw values through.
        book_title = meeting.book.title
        meeting_at = meeting.meeting_at
        meeting_timezone = meeting.timezone

        meeting.delete()

        notify_book_club(
            book_club,
            NotificationType.MEETING_DELETED,
            {
                "book_club": book_club,
                "book_title": book_title,
                "meeting_at": meeting_at,
                "meeting_timezone": meeting_timezone,
            },
            exclude_users=[membership.user],
        )

        messages.success(request, f"Meeting for {book_title} has been cancelled.")
        return redirect(f"{reverse('book_club_detail', kwargs={'book_club_id': book_club.id})}#meetings")

    if request.method == "POST":
        if not can_manage:
            return HttpResponseForbidden("You don't have permission to edit meetings.")

        form = MeetingEditForm(book_club, request.POST)
        if form.is_valid():
            meeting.book = form.cleaned_data["book"]
            meeting.meeting_at = form.cleaned_data["meeting_at"]
            meeting.meeting_location = form.cleaned_data["meeting_location"]
            meeting.save(update_fields=["book", "meeting_at", "meeting_location"])

            notify_book_club(
                book_club,
                NotificationType.MEETING_EDITED,
                {"meeting": meeting, "book_club": book_club},
                exclude_users=[membership.user],
            )

            messages.success(request, "Meeting updated successfully.")
            return redirect("meeting_detail", book_club_id=book_club.id, meeting_id=meeting.id)
    else:
        if not can_manage:
            messages.error(request, "You don't have permission to edit this meeting.")
            return redirect("meeting_detail", book_club_id=book_club.id, meeting_id=meeting.id)

        form = MeetingEditForm(
            book_club,
            initial={
                "book": meeting.book,
                "meeting_at": meeting.meeting_at,
                "meeting_location": meeting.meeting_location,
            },
        )

    return TemplateResponse(
        request,
        "core/meetings/meeting_edit.html",
        {
            "book_club": book_club,
            "meeting": meeting,
            "form": form,
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_rsvp_view(request: HttpRequest, book_club_id: UUID, meeting_id: UUID) -> HttpResponse:
    """Record the current member's RSVP (going, maybe, can't go) for an upcoming meeting.

    POST: Saves the answer from the ``response`` field and redirects back to where it was given:
    the meeting's own page when ``from`` is "meeting", otherwise the Meetings tab.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    meeting = get_object_or_404(Meeting, id=meeting_id, book_club=book_club)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    response = request.POST.get("response", "")
    if response not in MeetingRSVP.Response.values:
        return HttpResponse("Invalid RSVP response.", status=400)
    if meeting.meeting_at < timezone.now():
        messages.error(request, "This meeting has already happened.")
    else:
        MeetingRSVP.objects.set_response(meeting, membership.user, response)

    if request.POST.get("from") == "meeting":
        meeting_url = reverse("meeting_detail", kwargs={"book_club_id": book_club.id, "meeting_id": meeting.id})
        return redirect(f"{meeting_url}#rsvp-{meeting.id}")
    return redirect(f"{reverse('book_club_detail', kwargs={'book_club_id': book_club.id})}#meetings")


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_proposal_create_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Render and handle the meeting proposal creation form.

    GET: Display the form
    POST: Create the meeting proposal
    Only admins and managers can create proposals.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    # Role-based permission check (prevents superuser bypass)
    if not (membership.is_admin or membership.is_manager):
        return HttpResponseForbidden("You don't have permission to create meeting proposals.")
    today_date = timezone.now().date()

    if request.method == "POST":
        form = MeetingProposalForm(book_club=book_club, data=request.POST)

        if form.is_valid():
            proposal = MeetingProposal.objects.create_with_slots(
                book_club=book_club,
                created_by=request.user,
                title=form.cleaned_data["title"],
                description=form.cleaned_data.get("description", ""),
                selected_dates=form.cleaned_data["selected_dates"],
                time_start=form.cleaned_data["time_start"],
                time_end=form.cleaned_data["time_end"],
                closes_at=form.cleaned_data["closes_at"],
            )

            # Track meeting proposal creation
            with posthog.new_context():
                posthog.identify_context(str(request.user.id))
                posthog.capture(
                    "meeting_proposal_created",
                    properties={
                        "book_club_id": str(book_club.id),
                        "book_club_name": book_club.name,
                        "proposal_id": str(proposal.id),
                        "num_dates": len(form.cleaned_data["selected_dates"]),
                    },
                )

            # Send push notification to all members about new proposal
            notify_book_club(
                book_club,
                NotificationType.MEETING_PROPOSAL_OPEN,
                {"proposal": proposal, "book_club": book_club},
                exclude_users=[membership.user],
            )

            messages.success(request, f"Meeting proposal '{proposal.title}' created successfully!")
            return redirect("meeting_proposal_detail", book_club_id=book_club.id, proposal_id=proposal.id)

        return TemplateResponse(
            request,
            "core/meetings/meeting_proposal_create.html",
            {"form": form, "book_club": book_club, "today_date": today_date.isoformat()},
        )

    default_title = f"{timezone.now().strftime('%B')} meeting"  # e.g., "December meeting"

    # Default selected dates: next 6 days starting from today
    default_dates = [(today_date + timedelta(days=i)).isoformat() for i in range(6)]

    # Default closes_at: today at 7pm (matches form's default time_start)
    default_time_start = dt_time(19, 0)  # 7pm
    default_closes_at = datetime.combine(today_date, default_time_start).strftime("%Y-%m-%dT%H:%M")

    form = MeetingProposalForm(
        book_club=book_club,
        initial={
            "title": default_title,
            "selected_dates": default_dates,
            "closes_at": default_closes_at,
        },
    )
    return TemplateResponse(
        request,
        "core/meetings/meeting_proposal_create.html",
        {"form": form, "book_club": book_club, "today_date": today_date.isoformat()},
    )


@require_http_methods(["GET", "DELETE"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_proposal_detail_view(request: HttpRequest, book_club_id: UUID, proposal_id: UUID) -> HttpResponse:
    """Render the meeting proposal detail page or delete the proposal.

    GET: Shows the when2meet-style grid where members can mark their availability.
    DELETE: Deletes the proposal (admin only, converted to Datastar redirect by middleware).
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    back_url, back_text = resolve_back_navigation(
        request, book_club, book_club_id, MEETING_PROPOSAL_DETAIL_BACK_NAVIGATION, "meetings"
    )

    # Process status transitions (OPEN → CLOSED when closes_at has passed)
    MeetingProposal.objects.filter(book_club=book_club).process_status_transitions()

    proposal = get_object_or_404(MeetingProposal, id=proposal_id, book_club=book_club)
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)

    # Handle DELETE request (meeting managers only - role-based check)
    if request.method == "DELETE":
        if not (membership.is_admin or membership.is_manager):
            return HttpResponse("Forbidden", status=403)

        proposal_title = proposal.title
        proposal.delete()
        messages.success(request, f"Deleted meeting proposal '{proposal_title}'.")
        return redirect("meeting_proposal_list", book_club_id=book_club.id)

    # Handle GET request
    context = _build_proposal_context(request, book_club, proposal)
    context["back_url"] = back_url
    context["back_text"] = back_text

    return TemplateResponse(
        request,
        "core/meetings/meeting_proposal_detail.html",
        context,
    )


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_proposal_manage_view(request: HttpRequest, book_club_id: UUID, proposal_id: UUID) -> HttpResponse:
    """Render and handle the meeting proposal management page.

    GET: Shows edit form for proposal details.
    POST: Handles form submission and updates the proposal.

    Admin only, for DRAFT or OPEN proposals.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    proposal = get_object_or_404(MeetingProposal, id=proposal_id, book_club=book_club)

    # Check if user is admin
    can_manage = can_manage_meetings(request, book_club)

    # Only meeting managers can manage proposals
    if not can_manage:
        messages.error(request, "You don't have permission to manage this meeting proposal.")
        return redirect("meeting_proposal_detail", book_club_id=book_club.id, proposal_id=proposal.id)

    # Only allow managing DRAFT or OPEN proposals
    if proposal.status not in [MeetingProposal.Status.DRAFT, MeetingProposal.Status.OPEN]:
        messages.error(request, "Cannot manage proposals that are scheduled or canceled.")
        return redirect("meeting_proposal_detail", book_club_id=book_club.id, proposal_id=proposal.id)

    if request.method == "POST":
        # Handle form submission
        form = MeetingProposalEditForm(book_club=book_club, data=request.POST)

        if form.is_valid():
            # Update all fields
            proposal.title = form.cleaned_data["title"]
            proposal.description = form.cleaned_data["description"]
            proposal.selected_dates = form.cleaned_data["selected_dates"]
            proposal.time_start = form.cleaned_data["time_start"]
            proposal.time_end = form.cleaned_data["time_end"]
            proposal.closes_at = form.cleaned_data["closes_at"]

            proposal.save(
                update_fields=[
                    "title",
                    "description",
                    "selected_dates",
                    "time_start",
                    "time_end",
                    "closes_at",
                ]
            )

            # Format dates display for success message
            dates_display = proposal.dates_display_short

            messages.success(
                request,
                f"Meeting proposal updated: '{proposal.title}' "
                f"({dates_display}, "
                f"{proposal.time_start.strftime('%I:%M %p')} - {proposal.time_end.strftime('%I:%M %p')})",
            )

            # Reinitialize form with updated values for next edit
            form = MeetingProposalEditForm(
                book_club=book_club,
                initial={
                    "title": proposal.title,
                    "description": proposal.description,
                    "selected_dates": proposal.selected_dates,
                    "time_start": proposal.time_start,
                    "time_end": proposal.time_end,
                    "closes_at": timezone.localtime(proposal.closes_at).strftime("%Y-%m-%dT%H:%M"),
                },
            )
    else:
        # GET request - initialize form with current proposal values
        form = MeetingProposalEditForm(
            book_club=book_club,
            initial={
                "title": proposal.title,
                "description": proposal.description,
                "selected_dates": proposal.selected_dates,
                "time_start": proposal.time_start,
                "time_end": proposal.time_end,
                "closes_at": timezone.localtime(proposal.closes_at).strftime("%Y-%m-%dT%H:%M"),
            },
        )

    context = {
        "book_club": book_club,
        "proposal": proposal,
        "can_manage": can_manage,
        "edit_form": form,
    }

    return TemplateResponse(
        request,
        "core/meetings/meeting_proposal_manage.html",
        context,
    )


@require_GET
@login_required
@datastar_response
async def meeting_proposal_updates_stream(
    request: HttpRequest,
    book_club_id: UUID,
    proposal_id: UUID,
) -> AsyncGenerator[DatastarEvent]:
    """Stream real-time availability grid updates via SSE.

    Yields updated page HTML every 5 seconds. Datastar will intelligently morph only changed elements.
    """
    # Get book club and user once at the start
    book_club = await BookClub.objects.select_related().aget(id=book_club_id)
    user = await request.auser()

    async def event_generator() -> AsyncGenerator[DatastarEvent]:
        while True:
            try:
                # Fetch fresh proposal data
                proposal = await MeetingProposal.objects.aget(
                    id=proposal_id,
                    book_club=book_club,
                )

                # Get time slots (sync method, no DB queries)
                time_slots = proposal.get_time_slots()

                # Get user availability (async)
                user_availability = await proposal.aget_user_availability(user) if isinstance(user, User) else {}

                # Get availability summary (async)
                availability_summary = await proposal.aget_availability_summary()

                # Build grid data structure (sync helper)
                unique_dates, unique_times, grid_data = _build_availability_grid_data(
                    time_slots,
                    user_availability,
                    availability_summary,
                )

                # Render only the availability grid partial (not the entire page)
                # This avoids issues with CSRF tokens and keeps the finalize form intact
                html = await sync_to_async(render_to_string)(
                    "core/meetings/_availability_grid.html",
                    {
                        "book_club": book_club,
                        "proposal": proposal,
                        "unique_dates": unique_dates,
                        "unique_times": unique_times,
                        "grid_data": grid_data,
                        "is_accepting_availability": proposal.is_accepting_availability(),
                    },
                    request=request,
                )

                # Yield SSE event to update only the grid container
                yield SSE.patch_elements(html)

                # Wait 5 seconds before next update
                await asyncio.sleep(5)

            except MeetingProposal.DoesNotExist:
                logger.warning("Proposal %s no longer exists, closing SSE stream", proposal_id)
                break
            except BookClub.DoesNotExist:
                logger.warning("Book club %s no longer exists, closing SSE stream", book_club_id)
                break
            except Exception:
                logger.exception("Recoverable error in meeting proposal SSE stream")
                # Continue streaming even if one update fails
                await asyncio.sleep(5)

    return event_generator()


def _parse_datetime_strings(datetime_strings: list[str]) -> list[datetime]:
    """Parse list of ISO datetime strings into timezone-aware datetime objects.

    Args:
        datetime_strings: List of ISO format datetime strings.

    Returns:
        List of timezone-aware datetime objects.
    """
    parsed_datetimes = []
    for dt_str in datetime_strings:
        dt = datetime.fromisoformat(dt_str)
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt)
        parsed_datetimes.append(dt)
    return parsed_datetimes


def _extract_availability_datetimes(request: HttpRequest) -> list[str]:
    """Extract and validate datetime strings from datastar signals.

    Args:
        request: The HTTP request containing datastar signals.

    Returns:
        List of valid ISO datetime strings.

    Raises:
        ValueError: If signals are missing, invalid, or contain no valid datetimes.
    """
    signals = read_signals(request)
    if not signals:
        msg = "No signals received"
        raise ValueError(msg)

    datetimes_list = signals.get("datetimes")
    if not datetimes_list or not isinstance(datetimes_list, list):
        msg = "Missing datetimes signal"
        raise ValueError(msg)

    # Filter out empty strings or invalid values
    datetimes_list = [dt for dt in datetimes_list if dt and isinstance(dt, str)]
    if not datetimes_list:
        msg = "No valid datetimes provided"
        raise ValueError(msg)

    return datetimes_list


def _build_proposal_context(
    request: HttpRequest,
    book_club: BookClub,
    proposal: MeetingProposal,
) -> dict:
    """Build template context for meeting proposal detail view.

    Args:
        request: The HTTP request.
        book_club: The book club instance.
        proposal: The meeting proposal instance.

    Returns:
        Dictionary of context variables for the template.
    """
    time_slots = proposal.get_time_slots()
    user_availability = {} if not isinstance(request.user, User) else proposal.get_user_availability(request.user)
    availability_summary = proposal.get_availability_summary()

    # Build enhanced best_times structure with counts for display
    best_times_with_counts = []
    for slot, score in proposal.get_best_time_slots(limit=50, summary=availability_summary):
        counts = availability_summary.get(slot, {"unavailable": 0, "available": 0})
        best_times_with_counts.append(
            {
                "slot": slot,
                "score": score,
                "available": counts["available"],
            }
        )

    can_manage = can_manage_meetings(request, book_club)

    unique_dates, unique_times, grid_data = _build_availability_grid_data(
        time_slots,
        user_availability,
        availability_summary,
    )

    available_books = []
    if can_manage:
        available_books = list(book_club.get_available_books_for_override())
        if book_club.current_book and book_club.current_book not in available_books:
            available_books.append(book_club.current_book)

    return {
        "book_club": book_club,
        "proposal": proposal,
        "can_manage": can_manage,
        "unique_dates": unique_dates,
        "unique_times": unique_times,
        "grid_data": grid_data,
        "best_times": best_times_with_counts,
        "available_books": available_books,
        "is_accepting_availability": proposal.is_accepting_availability(),
        "is_closed": proposal.status == MeetingProposal.Status.CLOSED,
    }


def _bulk_update_availabilities(
    proposal: MeetingProposal,
    user: User,
    datetimes: list[datetime],
    availability_level: int,
) -> None:
    """Bulk update or create availability records for the given datetimes.

    Args:
        proposal: The meeting proposal.
        user: The user whose availability to update.
        datetimes: List of datetime objects to update.
        availability_level: The availability level to set.
    """
    # Fetch existing records in one query
    existing_availabilities = MeetingAvailability.objects.filter(
        proposal=proposal,
        user=user,
        datetime__in=datetimes,
    )

    # Update existing records
    existing_datetimes = set()
    records_to_update = []
    for avail in existing_availabilities:
        avail.availability_level = availability_level
        records_to_update.append(avail)
        existing_datetimes.add(avail.datetime)

    if records_to_update:
        MeetingAvailability.objects.bulk_update(records_to_update, ["availability_level"])

    # Create new records for datetimes that don't exist yet
    new_datetimes = [dt for dt in datetimes if dt not in existing_datetimes]
    if new_datetimes:
        new_records = [
            MeetingAvailability(
                proposal=proposal,
                user=user,
                datetime=dt,
                availability_level=availability_level,
            )
            for dt in new_datetimes
        ]
        MeetingAvailability.objects.bulk_create(new_records)


def _build_availability_grid_data(
    time_slots: list,  # type: ignore[type-arg]
    user_availability: dict,  # type: ignore[type-arg]
    availability_summary: dict,  # type: ignore[type-arg]
) -> tuple[list, list, dict]:
    """Build the grid data structure for the availability template.

    Args:
        time_slots: List of all time slots in the proposal.
        user_availability: Dictionary mapping datetime to user's availability level.
        availability_summary: Dictionary mapping datetime to aggregated counts.

    Returns:
        Tuple of (unique_dates, unique_times, grid_data).
    """
    unique_dates = sorted({slot.date() for slot in time_slots})
    unique_times = sorted({slot.time() for slot in time_slots})

    # Build lookup dict for O(1) slot access instead of O(n) search per cell
    slot_lookup = {(s.date(), s.time()): s for s in time_slots}

    grid_data = {}
    for date in unique_dates:
        grid_data[date] = {}
        for time in unique_times:
            matching_slot = slot_lookup.get((date, time))
            if matching_slot:
                summary = availability_summary.get(matching_slot, {"unavailable": 0, "available": 0})
                grid_data[date][time] = {
                    "slot": matching_slot,
                    "user_level": user_availability.get(matching_slot, 0),
                    "summary": summary,
                }

    return unique_dates, unique_times, grid_data


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_proposal_availability_update_view(
    request: HttpRequest,
    book_club_id: UUID,
    proposal_id: UUID,
) -> TemplateResponse | JsonResponse:
    """Handle datastar updates to user availability for a meeting proposal.

    Expects datastar signal:
    - datetimes: Array of ISO format datetime strings (single or multiple)

    Sets all selected slots to the same level based on the first cell (cycles 0 → 1 → 2 → 0).

    Returns updated availability grid HTML for immediate feedback. SSE stream provides updates to other users.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    proposal = get_object_or_404(MeetingProposal, id=proposal_id, book_club=book_club)

    if not proposal.is_accepting_availability():
        return JsonResponse(
            {"error": "This meeting proposal is no longer accepting availability responses."},
            status=400,
        )

    # View is login_required so request.user is guaranteed to be a User instance
    if not isinstance(request.user, User):
        return JsonResponse({"error": "Authentication required"}, status=401)

    try:
        datetimes_list = _extract_availability_datetimes(request)

        # Get the level for the first datetime to determine what level to set for all
        first_dt_str = datetimes_list[0]
        first_dt = datetime.fromisoformat(first_dt_str)
        if timezone.is_naive(first_dt):
            first_dt = timezone.make_aware(first_dt)

        # Get current level of first cell
        try:
            current_availability = MeetingAvailability.objects.get(
                proposal=proposal,
                user=request.user,
                datetime=first_dt,
            )
            current_level = current_availability.availability_level
        except MeetingAvailability.DoesNotExist:
            current_level = 0

        # Calculate next level
        next_level = (current_level + 1) % 2

        # Parse all datetimes once
        parsed_datetimes = _parse_datetime_strings(datetimes_list)

        # Bulk update/create availability records
        _bulk_update_availabilities(proposal, request.user, parsed_datetimes, next_level)

        # Track availability submission
        with posthog.new_context():
            posthog.identify_context(str(request.user.id))
            posthog.capture(
                "meeting_availability_submitted",
                properties={
                    "book_club_id": str(book_club.id),
                    "book_club_name": book_club.name,
                    "proposal_id": str(proposal.id),
                    "slots_updated": len(parsed_datetimes),
                    "availability_level": next_level,
                },
            )

        # Prepare context and return updated view
        context = _build_proposal_context(request, book_club, proposal)
        return TemplateResponse(
            request,
            "core/meetings/meeting_proposal_detail.html",
            context,
        )

    except ValueError as e:
        # Client validation error (e.g., no valid datetimes) - log as warning, not error
        logger.warning("Invalid availability request: %s", e)
        return JsonResponse({"error": str(e)}, status=400)
    except (json.JSONDecodeError, KeyError) as e:
        # Unexpected error - log with full traceback
        logger.exception("Error updating availability")
        return JsonResponse({"error": str(e)}, status=400)


@require_POST
@login_required
@permission_required("core.manage_meetings", (BookClub, "id", "book_club_id"))
def meeting_proposal_finalize_view(request: HttpRequest, book_club_id: UUID, proposal_id: UUID) -> HttpResponse:
    """Finalize a meeting proposal by converting it to a scheduled Meeting.

    Expects POST data with:
    - selected_datetime: ISO format datetime string
    - book_id: UUID of the book for this meeting
    - meeting_location: String location (optional)

    Only book club admins can finalize proposals.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    proposal = get_object_or_404(MeetingProposal, id=proposal_id, book_club=book_club)

    if proposal.status not in (MeetingProposal.Status.OPEN, MeetingProposal.Status.CLOSED):
        messages.error(request, "This meeting proposal cannot be finalized.")
        return redirect("meeting_proposal_detail", book_club_id=book_club.id, proposal_id=proposal.id)

    try:
        selected_datetime_str = request.POST.get("selected_datetime")
        book_id = request.POST.get("book_id")
        meeting_location = request.POST.get("meeting_location", "")

        if not selected_datetime_str:
            messages.error(request, "Please provide a date and time.")
            return redirect("meeting_proposal_detail", book_club_id=book_club.id, proposal_id=proposal.id)

        # Get the book - use provided book_id or default to current book
        if book_id:
            book = get_object_or_404(Book, id=book_id)
        elif book_club.current_book:
            book = book_club.current_book
        else:
            messages.error(request, "Please select a book for this meeting.")
            return redirect("meeting_proposal_detail", book_club_id=book_club.id, proposal_id=proposal.id)

        # Parse selected datetime
        selected_dt = datetime.fromisoformat(selected_datetime_str)
        if timezone.is_naive(selected_dt):
            selected_dt = timezone.make_aware(selected_dt)

        # Capture scheduler's timezone
        scheduler_timezone = request.COOKIES.get("django_timezone") or request.session.get("django_timezone") or "UTC"

        # Create the meeting
        meeting = Meeting.objects.create(
            book_club=book_club,
            in_charge_user=proposal.created_by,
            book=book,
            meeting_at=selected_dt,
            meeting_location=meeting_location,
            timezone=scheduler_timezone,
            proposal=proposal,
        )
        meeting.log_scheduled(request.user)  # type: ignore[arg-type]

        # Track meeting scheduled
        with posthog.new_context():
            posthog.identify_context(str(request.user.id))
            posthog.capture(
                "meeting_scheduled",
                properties={
                    "book_club_id": str(book_club.id),
                    "book_club_name": book_club.name,
                    "meeting_id": str(meeting.id),
                    "proposal_id": str(proposal.id),
                    "book_id": str(book.id),
                    "book_title": book.title,
                },
            )

        # Mark proposal as scheduled
        proposal.status = MeetingProposal.Status.SCHEDULED
        proposal.save(update_fields=["status", "updated_at"])

        # Send push notification about scheduled meeting
        notify_book_club(
            book_club,
            NotificationType.MEETING_SCHEDULED,
            {"meeting": meeting, "proposal": proposal, "book_club": book_club},
            exclude_users=[proposal.created_by],
        )

        messages.success(request, f"Meeting scheduled for {selected_dt.strftime('%B %d, %Y at %I:%M %p')}!")
        return redirect("book_club_detail", book_club_id=book_club.id)

    except (ValueError, KeyError) as e:
        logger.exception("Error finalizing meeting proposal")
        messages.error(request, f"Error finalizing meeting: {e}")
        return redirect("meeting_proposal_detail", book_club_id=book_club.id, proposal_id=proposal.id)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def meeting_ics_download_view(request: HttpRequest, book_club_id: UUID, meeting_id: UUID) -> HttpResponse:  # noqa: ARG001
    """Download ICS calendar file for a meeting.

    Args:
        request: The HTTP request.
        book_club_id: The book club ID.
        meeting_id: The meeting ID.

    Returns:
        HttpResponse with ICS file content.
    """
    meeting = Meeting.objects.select_related("book_club", "book").get(
        id=meeting_id,
        book_club_id=book_club_id,
    )

    ics_content = meeting.generate_ics()

    # Create a safe filename from book club and book title
    safe_book_club = "".join(c if c.isalnum() else "-" for c in meeting.book_club.name).lower()
    safe_book = "".join(c if c.isalnum() else "-" for c in meeting.book.title).lower()
    filename = f"{safe_book_club}-{safe_book}.ics"

    response = HttpResponse(ics_content, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response
