"""Poll creation and management views."""

from __future__ import annotations

import json
import logging
import math
from datetime import timedelta
from typing import TYPE_CHECKING

import posthog

if TYPE_CHECKING:
    from uuid import UUID

    from core.services.rcv import RCVBordaPoints, RCVResult

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.decorators import permission_required
from core.forms import (
    PollCreateForm,
    PollOptionEditForm,
    PollOptionForm,
    PollSuggesterSelectionForm,
    PollUpdateTimesForm,
    VoteForm,
)
from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubMembership,
    BookClubPoll,
    BookClubPollOption,
    BookClubPollVote,
    User,
)
from core.notifications import NotificationType, notify_user
from core.notifications.models import SentReminderRecord
from core.views.navigation import resolve_back_navigation

logger = logging.getLogger("django")

# Back navigation mapping for poll_detail_view
# Format: key -> (back_text_template, url_name, needs_book_club_id, url_fragment)
# {club_name} in back_text_template is replaced with the book club name
POLL_DETAIL_BACK_NAVIGATION: dict[str, tuple[str, str, bool, str]] = {
    "overview": ("{club_name}", "book_club_detail", True, ""),
    "books": ("{club_name}", "book_club_detail", True, "#books"),
    "choose": ("{club_name}", "book_club_detail", True, "#books"),
    "history": ("Poll History", "poll_list", True, ""),
    "book-detail": ("Book Details", "book_club_detail", True, "#books"),
}

if TYPE_CHECKING:
    from uuid import UUID

    from django.http import HttpRequest


def _handle_poll_creation_and_redirect(
    request: HttpRequest,
    book_club: BookClub,
    user: User,
    form: PollCreateForm,
) -> HttpResponse:
    """Handle poll creation (or duplication) and redirect to appropriate page.

    Args:
        request: The HTTP request.
        book_club: The book club the poll belongs to.
        user: The user creating the poll.
        form: The validated form.

    Returns:
        Redirect response to the appropriate page.
    """
    # Check if this is a duplication
    duplicate_source_id = request.session.pop(f"duplicate_poll_source_{book_club.id}", None)
    should_close_original = request.session.pop(f"duplicate_poll_close_original_{book_club.id}", False)

    if duplicate_source_id:
        # Duplicate the source poll using manager method
        try:
            source_poll = BookClubPoll.objects.get(id=duplicate_source_id, book_club=book_club)

            # Cancel the original poll if requested
            if should_close_original:
                try:
                    source_poll.cancel_poll(canceled_by_user=user)
                    messages.info(request, f"Original poll '{source_poll.display_title}' has been canceled.")
                except ValueError as e:
                    messages.warning(request, f"Could not cancel original poll: {e}. Creating duplicate anyway.")

            poll = BookClubPoll.objects.duplicate_poll(
                source_poll=source_poll,
                owned_by_user=user,
                poll_opens_at=form.cleaned_data["poll_opens_at"],
                poll_closes_at=form.cleaned_data["poll_closes_at"],
                title=form.cleaned_data.get("title", ""),
            )

            # Use same redirect logic as normal poll creation
            if poll.can_user_add_option(user):
                messages.success(request, "Book poll created with duplicated configuration!")
                return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

            messages.success(request, "Book poll created with duplicated configuration!")
            return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)
        except BookClubPoll.DoesNotExist:
            messages.error(request, "Source poll not found.")
            return redirect("poll_create", book_club_id=book_club.id)

    # Create poll without options (normal flow)
    poll = BookClubPoll.objects.create_poll(
        book_club=book_club,
        owned_by_user=user,
        voting_type=form.cleaned_data["voting_type"],
        poll_opens_at=form.cleaned_data["poll_opens_at"],
        poll_closes_at=form.cleaned_data["poll_closes_at"],
        title=form.cleaned_data.get("title", ""),
    )

    # Track poll creation
    with posthog.new_context():
        posthog.identify_context(str(user.id))
        posthog.capture(
            "poll_created",
            properties={
                "book_club_id": str(book_club.id),
                "book_club_name": book_club.name,
                "poll_id": str(poll.id),
                "voting_type": poll.voting_type,
            },
        )

    # Redirect logic after poll creation
    config = book_club.get_configuration()

    # Check if we need to select suggesters for PICK_X type
    if config and config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.PICK_X:
        messages.success(request, "Book poll created! Now select members to suggest books.")
        return redirect("poll_select_suggesters", book_club_id=book_club.id, poll_id=poll.id)

    # For ONE_PER_MEMBER, notify all eligible members that they can suggest
    if config and config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.ONE_PER_MEMBER:
        _notify_one_per_member_suggesters(poll, book_club, user)

    # Check if the creator can add options (is a suggester)
    if poll.can_user_add_option(user):
        messages.success(request, "Book poll created! Now add book options.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    messages.success(request, "Book poll created successfully!")
    return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def poll_create_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Render and handle poll creation form.

    GET: Display the simple poll creation form
    POST: Create the poll and redirect to poll management page

    Poll options are added separately on the poll management page.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    # Role-based permission check (prevents superuser bypass)
    if not (membership.is_admin or membership.is_manager):
        return HttpResponseForbidden("You don't have permission to create polls.")

    user = membership.user

    if request.method == "POST":
        form = PollCreateForm(request.POST)

        if form.is_valid():
            return _handle_poll_creation_and_redirect(request, book_club, user, form)

        return TemplateResponse(
            request,
            "core/poll_create.html",
            {
                "form": form,
                "book_club": book_club,
            },
        )

    # GET request - show initial form with default times
    # Default open time: tomorrow at the next hour (suggestion phase)
    # Default close time: 24 hours after poll opens (voting phase)
    # Use localtime to get the current time in the user's active timezone
    now = timezone.localtime(timezone.now())
    tomorrow = now + timedelta(days=1)
    # Round up to the next hour
    next_hour = tomorrow.replace(minute=0, second=0, microsecond=0)
    if tomorrow.minute > 0 or tomorrow.second > 0:
        next_hour += timedelta(hours=1)

    # Default close time is 24 hours after poll opens
    default_close_hour = next_hour + timedelta(hours=24)

    # Format the datetimes for datetime-local input (without timezone info)
    # The datetime-local input expects naive datetime strings in the user's local timezone
    default_open_time = next_hour.strftime("%Y-%m-%dT%H:%M")
    default_close_time = default_close_hour.strftime("%Y-%m-%dT%H:%M")

    # Generate default poll title
    owner_name = user.get_full_name() or user.username
    date_str = now.strftime("%b %-d")
    default_title = f"{owner_name}'s book poll on {date_str}"

    # Get eligibility info for display
    config = book_club.get_configuration()
    eligible_members = _get_eligible_members_for_poll(book_club)

    # Handle poll duplication
    duplicate_poll_id = request.GET.get("duplicate")
    close_original = request.GET.get("close_original") == "true"
    source_poll = None
    form_initial = {
        "title": default_title,
        "poll_opens_at": default_open_time,
        "poll_closes_at": default_close_time,
    }

    if duplicate_poll_id:
        try:
            source_poll = get_object_or_404(
                BookClubPoll,
                id=duplicate_poll_id,
                book_club=book_club,
            )

            # Pre-fill form with source poll's voting type
            form_initial["voting_type"] = source_poll.voting_type

            # Store source poll ID and close_original flag in session for POST handler
            request.session[f"duplicate_poll_source_{book_club.id}"] = str(source_poll.id)
            request.session[f"duplicate_poll_close_original_{book_club.id}"] = close_original
            request.session.modified = True

        except BookClubPoll.DoesNotExist, ValueError:
            messages.error(request, "Source poll not found.")
            return redirect("poll_create", book_club_id=book_club.id)

    return TemplateResponse(
        request,
        "core/poll_create.html",
        {
            "form": PollCreateForm(initial=form_initial),
            "book_club": book_club,
            "config": config,
            "eligible_members": eligible_members,
            "source_poll": source_poll,
            "close_original": close_original,
        },
    )


def _notify_one_per_member_suggesters(poll: BookClubPoll, book_club: BookClub, creator: User) -> None:
    """Notify all eligible members that they can suggest books for a ONE_PER_MEMBER poll.

    Also sends POLL_SUGGESTION_CLOSING_SOON if the suggestion window is within 2h15m.

    Args:
        poll: The poll to notify about.
        book_club: The book club the poll belongs to.
        creator: The user who created the poll (excluded from notifications).
    """
    context = {"poll": poll, "book_club": book_club}
    time_until_open = poll.poll_opens_at - timezone.now()
    suggestion_window_closing_soon = timedelta(0) < time_until_open <= timedelta(hours=2, minutes=15)

    for member in book_club.members.exclude(id=creator.id):
        if poll.could_user_add_option(member):
            notify_user(member, NotificationType.POLL_SUGGESTOR_SELECTED, context)
            # Also send reminder if suggestion window is closing soon
            if suggestion_window_closing_soon:
                notify_user(member, NotificationType.POLL_SUGGESTION_CLOSING_SOON, context)
                SentReminderRecord.objects.record_sent(poll, "suggestion_closing_soon", member)


def _get_eligible_members_for_poll(book_club: BookClub) -> list[User]:
    """Get eligible members for poll suggester selection.

    Args:
        book_club: The book club to get eligible members for.

    Returns:
        List of eligible User objects based on rotation tracking settings and bad standing restrictions.
    """
    # Get base eligible members based on rotation tracking
    if book_club.is_rotation_enabled():
        active_rotation = book_club.get_active_rotation()
        if active_rotation:
            eligible_members = [rm.membership.user for rm in active_rotation.get_in_rotation_members()]
        else:
            eligible_members = list(book_club.members.all())
    else:
        eligible_members = list(book_club.members.all())

    # Filter out bad standing members if restriction is enabled
    config = book_club.get_configuration()
    if config and config.restrict_suggesting_bad_standing:
        # Get bad standing member user IDs
        bad_standing_user_ids = set(
            book_club.memberships.filter(status=BookClubMembership.Status.BAD).values_list("user_id", flat=True)
        )
        # Filter out bad standing members
        eligible_members = [user for user in eligible_members if user.id not in bad_standing_user_ids]

    # Filter based on reading requirements if configured
    if config and config.suggestor_permission_type != BookClubConfiguration.SuggesterPermissionType.FREE:
        # Filter eligible members based on reading requirements
        # Members still reading the current book stay eligible, since a promise lets them suggest
        eligible_members = [
            user for user in eligible_members if book_club.can_user_suggest(user, assume_promise=True)[0]
        ]

    return eligible_members


def _process_manual_selection(
    poll: BookClubPoll,
    selected_member_ids: list[str],
    eligible_members: list[User],
) -> tuple[list[User], str | None]:
    """Process manual member selection for a poll.

    Args:
        poll: The poll to select suggesters for.
        selected_member_ids: List of user IDs to select.
        eligible_members: List of eligible users.

    Returns:
        Tuple of (selected users, error message or None).
    """
    if not selected_member_ids:
        return [], "Pick at least one member to suggest books."

    selected = []
    for member_id in selected_member_ids:
        try:
            user_obj = User.objects.get(id=member_id)
            if user_obj not in eligible_members:
                return [], f"User {user_obj.username} is not eligible for selection."
            selected.append(user_obj)
        except User.DoesNotExist:
            return [], f"User with ID {member_id} does not exist."

    poll.selected_suggestors.set(selected)
    poll.save()

    # Send push notifications to selected suggestors
    for user in selected:
        notify_user(
            user,
            NotificationType.POLL_SUGGESTOR_SELECTED,
            {"poll": poll, "book_club": poll.book_club},
        )

    # If suggestion window is closing soon, also send the reminder
    # This handles the case where suggestors are selected late
    time_until_open = poll.poll_opens_at - timezone.now()
    if timedelta(0) < time_until_open <= timedelta(hours=2, minutes=15):
        for user in selected:
            if poll.could_user_add_option(user) and not SentReminderRecord.objects.has_been_sent(
                poll, "suggestion_closing_soon", user
            ):
                notify_user(
                    user,
                    NotificationType.POLL_SUGGESTION_CLOSING_SOON,
                    {"poll": poll, "book_club": poll.book_club},
                )
                SentReminderRecord.objects.record_sent(poll, "suggestion_closing_soon", user)

    return selected, None


def _create_selection_success_message(
    selected: list[User],
    num_requested: int,
    *,
    has_shortage: bool,
) -> str:
    """Create a success message for member selection.

    Args:
        selected: List of selected users.
        num_requested: Number of members originally requested.
        has_shortage: Whether there's a member shortage.

    Returns:
        Success message string.
    """
    if len(selected) == 0:
        return "No members selected. Members can be selected later if needed."

    member_list = ", ".join(u.username for u in selected)
    suggestions_per = math.ceil(num_requested / len(selected)) if has_shortage else 1

    if suggestions_per > 1:
        return f"Selected {len(selected)} members: {member_list}. Each can suggest {suggestions_per} books."
    return f"Selected {len(selected)} members: {member_list}"


def _get_poll_selection_state_key(poll_id: UUID, key: str) -> str:
    """Generate session key for poll selection state.

    Args:
        poll_id: The poll ID.
        key: The state key (e.g., 'selected_suggesters', 'selection_mode').

    Returns:
        Session key string.
    """
    return f"poll_{poll_id}_{key}"


def _get_selected_suggesters(request: HttpRequest, poll_id: UUID) -> list[str]:
    """Get selected suggester IDs from session.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.

    Returns:
        List of selected user IDs.
    """
    key = _get_poll_selection_state_key(poll_id, "selected_suggesters")
    return request.session.get(key, [])


def _set_selected_suggesters(request: HttpRequest, poll_id: UUID, member_ids: list[str]) -> None:
    """Set selected suggester IDs in session.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.
        member_ids: List of user IDs to store.
    """
    key = _get_poll_selection_state_key(poll_id, "selected_suggesters")
    request.session[key] = member_ids
    request.session.modified = True


def _get_selection_mode(request: HttpRequest, poll_id: UUID) -> str:
    """Get selection mode from session.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.

    Returns:
        Selection mode ('random' or 'manual'), defaults to 'random'.
    """
    key = _get_poll_selection_state_key(poll_id, "selection_mode")
    return request.session.get(key, "random")


def _set_selection_mode(request: HttpRequest, poll_id: UUID, mode: str) -> None:
    """Set selection mode in session.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.
        mode: The selection mode ('random' or 'manual').
    """
    key = _get_poll_selection_state_key(poll_id, "selection_mode")
    request.session[key] = mode
    request.session.modified = True


def _clear_poll_selection_state(request: HttpRequest, poll_id: UUID) -> None:
    """Clear all session state for a poll selection.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.
    """
    for key_suffix in ["selected_suggesters", "selection_mode", "excluded_from_draw"]:
        key = _get_poll_selection_state_key(poll_id, key_suffix)
        request.session.pop(key, None)
    request.session.modified = True


def _get_excluded_from_draw(request: HttpRequest, poll_id: UUID) -> list[str]:
    """Get the IDs of members taken out of the random draw, from session.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.

    Returns:
        List of user IDs left out of the wheel and the random pick.
    """
    key = _get_poll_selection_state_key(poll_id, "excluded_from_draw")
    return request.session.get(key, [])


def _set_excluded_from_draw(request: HttpRequest, poll_id: UUID, member_ids: list[str]) -> None:
    """Set the IDs of members taken out of the random draw, in session.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.
        member_ids: List of user IDs to leave out.
    """
    key = _get_poll_selection_state_key(poll_id, "excluded_from_draw")
    request.session[key] = member_ids
    request.session.modified = True


def _draw_context(eligible_members: list[User], excluded_ids: list[str], num_requested: int) -> dict:
    """Build template context for the random draw (wheel or one-click pick).

    Args:
        eligible_members: List of eligible users.
        excluded_ids: IDs of members taken out of the draw.
        num_requested: Number of suggesters the club asks for.

    Returns:
        Context with who is in the draw and how many will be picked.
    """
    in_draw = [member for member in eligible_members if str(member.id) not in excluded_ids]
    num_in_draw = len(in_draw)
    draw_num_to_select = min(num_in_draw, num_requested)
    draw_has_shortage = num_in_draw < num_requested
    draw_suggestions_per_member = (
        math.ceil(num_requested / draw_num_to_select) if draw_has_shortage and draw_num_to_select > 0 else 1
    )
    return {
        "draw_excluded_ids": excluded_ids,
        "num_in_draw": num_in_draw,
        "draw_num_to_select": draw_num_to_select,
        "draw_has_shortage": draw_has_shortage,
        "draw_suggestions_per_member": draw_suggestions_per_member,
        "eligible_members_json": _eligible_members_json(in_draw),
    }


def _eligible_members_json(eligible_members: list[User]) -> str:
    """Serialize eligible members for the selection wheel script.

    Args:
        eligible_members: List of eligible users.

    Returns:
        JSON list of {"id", "username"} objects.
    """
    return json.dumps([{"id": str(m.id), "username": m.username} for m in eligible_members])


def _update_suggester_selection(
    request: HttpRequest,
    poll_id: UUID,
    user_id: str,
    *,
    selected: bool,
    num_to_select: int,
) -> None:
    """Update the suggester selection state.

    Args:
        request: The HTTP request.
        poll_id: The poll ID.
        user_id: The user ID to add or remove.
        selected: True to add, False to remove.
        num_to_select: Maximum number of members that can be selected.
    """
    selected_member_ids = _get_selected_suggesters(request, poll_id)

    if selected and user_id not in selected_member_ids:
        # Check max limit
        if len(selected_member_ids) >= num_to_select:
            messages.error(
                request,
                f"Cannot select more than {num_to_select} member{'s' if num_to_select != 1 else ''}.",
            )
        else:
            selected_member_ids.append(user_id)
            _set_selected_suggesters(request, poll_id, selected_member_ids)
    elif not selected and user_id in selected_member_ids:
        selected_member_ids.remove(user_id)
        _set_selected_suggesters(request, poll_id, selected_member_ids)


@require_http_methods(["GET", "POST"])
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_select_suggesters_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Select members to suggest books for a PICK_X poll (random or manual).

    GET: Display the selection page with toggle between random/manual modes
    POST: Perform random or manual selection and redirect to poll manage page
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    poll = get_object_or_404(BookClubPoll, id=poll_id, book_club=book_club)

    # Verify this is a PICK_X poll
    config = book_club.get_configuration()
    if not config or config.poll_suggestor_type != BookClubConfiguration.PollSuggesterType.PICK_X:
        messages.error(request, "This book poll does not require member selection.")
        return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)

    # Get eligible members
    eligible_members = _get_eligible_members_for_poll(book_club)

    # Get excluded members due to bad standing
    excluded_members = []
    if config and config.restrict_suggesting_bad_standing:
        bad_standing_memberships = book_club.memberships.filter(status=BookClubMembership.Status.BAD).select_related(
            "user"
        )
        excluded_members = [m.user for m in bad_standing_memberships]

    # Calculate constraints
    num_eligible = len(eligible_members)
    num_requested = config.poll_suggestor_x or 0
    has_shortage = num_eligible < num_requested
    num_to_select = min(num_eligible, num_requested)

    # Initialize the form
    form = PollSuggesterSelectionForm(
        request.POST or None,
        max_members=num_to_select,
    )

    if request.method == "POST" and form.is_valid():
        try:
            username = str(request.user)
            membership = get_object_or_404(
                BookClubMembership,
                user__username=username,
                book_club=book_club,
            )
            user = membership.user

            # Get selection mode from session (no longer from form)
            selection_mode = _get_selection_mode(request, poll_id)

            if selection_mode == "random":
                # Draw only from the members still ticked in the draw list
                excluded_ids = _get_excluded_from_draw(request, poll_id)
                draw = _draw_context(eligible_members, excluded_ids, num_requested)
                has_shortage = draw["draw_has_shortage"]
                selected, error = [], "Tick at least one member to put in the draw."
                if draw["num_in_draw"] > 0:
                    selected, error = poll.select_random_suggesters(selected_by=user, exclude_ids=excluded_ids), None
            else:
                # Get selected members from session instead of form
                selected_member_ids = _get_selected_suggesters(request, poll_id)
                selected, error = _process_manual_selection(poll, selected_member_ids, eligible_members)
            if error:
                messages.error(request, error)
                return redirect("poll_select_suggesters", book_club_id=book_club.id, poll_id=poll.id)

            msg = _create_selection_success_message(selected, num_requested, has_shortage=has_shortage)
            messages.success(request, msg)

            # Clear session state after successful selection
            _clear_poll_selection_state(request, poll_id)

            # Check if the current user is a selected suggester
            if poll.can_user_add_option(user):
                return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)
            return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)

        except (ValueError, PermissionError) as e:
            messages.error(request, str(e))
            return redirect("poll_select_suggesters", book_club_id=book_club.id, poll_id=poll.id)

    # Calculate suggestions per member (using same logic as model method)
    suggestions_per_member = math.ceil(num_requested / num_to_select) if has_shortage and num_to_select > 0 else 1

    # Get current session state (initialize if not present)
    selected_member_ids = _get_selected_suggesters(request, poll_id)
    selection_mode = _get_selection_mode(request, poll_id)

    # Calculate books per member for manual mode based on current selection
    books_per_member = 1
    if selection_mode == "manual" and len(selected_member_ids) > 0:
        books_per_member = math.ceil(num_requested / len(selected_member_ids))

    # GET request - show selection page
    return TemplateResponse(
        request,
        "core/poll_select_suggesters.html",
        {
            "book_club": book_club,
            "poll": poll,
            "config": config,
            "form": form,
            "eligible_members": eligible_members,
            "excluded_members": excluded_members,
            "num_to_select": num_to_select,
            "num_requested": num_requested,
            "has_shortage": has_shortage,
            "suggestions_per_member": suggestions_per_member,
            "selected_member_ids": selected_member_ids,
            "selection_mode": selection_mode,
            "books_per_member": books_per_member,
            **_draw_context(eligible_members, _get_excluded_from_draw(request, poll_id), num_requested),
        },
    )


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_toggle_selection_mode_view(
    request: HttpRequest,
    book_club_id: UUID,
    poll_id: UUID,
) -> TemplateResponse:
    """Toggle between random and manual selection modes.

    Expects JSON body with {"mode": "random"/"manual"}.
    Returns full poll_select_suggesters template for DataStar merging.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    poll = get_object_or_404(BookClubPoll, id=poll_id, book_club=book_club)

    # Verify this is a PICK_X poll
    config = book_club.get_configuration()
    if not config or config.poll_suggestor_type != BookClubConfiguration.PollSuggesterType.PICK_X:
        messages.error(request, "This book poll does not require member selection.")
        return TemplateResponse(
            request,
            "core/poll_select_suggesters.html",
            {
                "book_club": book_club,
                "poll": poll,
            },
        )

    # Parse JSON body
    try:
        data = json.loads(request.body)
        mode = data.get("mode")

        if mode not in ["random", "manual"]:
            messages.error(request, "Invalid selection mode. Must be 'random' or 'manual'.")
        else:
            _set_selection_mode(request, poll_id, mode)
    except json.JSONDecodeError:
        messages.error(request, "Invalid JSON in request body.")

    # Get eligible and excluded members
    eligible_members = _get_eligible_members_for_poll(book_club)
    excluded_members = []
    if config and config.restrict_suggesting_bad_standing:
        bad_standing_memberships = book_club.memberships.filter(status=BookClubMembership.Status.BAD).select_related(
            "user"
        )
        excluded_members = [m.user for m in bad_standing_memberships]

    # Calculate constraints
    num_eligible = len(eligible_members)
    num_requested = config.poll_suggestor_x or 0
    has_shortage = num_eligible < num_requested
    num_to_select = min(num_eligible, num_requested)
    suggestions_per_member = math.ceil(num_requested / num_to_select) if has_shortage and num_to_select > 0 else 1

    # Get current session state
    selected_member_ids = _get_selected_suggesters(request, poll_id)
    selection_mode = _get_selection_mode(request, poll_id)

    # Calculate books per member for manual mode based on current selection
    books_per_member = 1
    if selection_mode == "manual" and len(selected_member_ids) > 0:
        books_per_member = math.ceil(num_requested / len(selected_member_ids))

    # Return full template for DataStar merging
    return TemplateResponse(
        request,
        "core/poll_select_suggesters.html",
        {
            "book_club": book_club,
            "poll": poll,
            "config": config,
            "form": PollSuggesterSelectionForm(max_members=num_to_select),
            "eligible_members": eligible_members,
            "excluded_members": excluded_members,
            "num_to_select": num_to_select,
            "num_requested": num_requested,
            "has_shortage": has_shortage,
            "suggestions_per_member": suggestions_per_member,
            "selected_member_ids": selected_member_ids,
            "selection_mode": selection_mode,
            "books_per_member": books_per_member,
            **_draw_context(eligible_members, _get_excluded_from_draw(request, poll_id), num_requested),
        },
    )


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_suggester_toggle_view(
    request: HttpRequest,
    book_club_id: UUID,
    poll_id: UUID,
    user_id: str,
) -> TemplateResponse:
    """Add or remove a member from the temporary selection.

    Expects JSON body with {"selected": true/false}.
    Returns full poll_select_suggesters template for DataStar merging.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    poll = get_object_or_404(BookClubPoll, id=poll_id, book_club=book_club)

    # Verify this is a PICK_X poll
    config = book_club.get_configuration()
    if not config or config.poll_suggestor_type != BookClubConfiguration.PollSuggesterType.PICK_X:
        messages.error(request, "This book poll does not require member selection.")
        return TemplateResponse(
            request,
            "core/poll_select_suggesters.html",
            {
                "book_club": book_club,
                "poll": poll,
            },
        )

    # Get eligible members
    eligible_members = _get_eligible_members_for_poll(book_club)
    eligible_user_ids = {str(user.id) for user in eligible_members}

    # Verify user is eligible
    if user_id not in eligible_user_ids:
        messages.error(request, "Selected user is not eligible for this book poll.")
    else:
        # Parse JSON body
        try:
            data = json.loads(request.body)
            selected = data.get("selected")

            if selected is None:
                messages.error(request, "Missing 'selected' field in request body.")
            elif not isinstance(selected, bool):
                messages.error(request, "'selected' must be a boolean value.")
            else:
                # Calculate constraints
                num_eligible = len(eligible_members)
                num_requested = config.poll_suggestor_x or 0
                has_shortage = num_eligible < num_requested
                num_to_select = min(num_eligible, num_requested)

                # Update selection using helper
                _update_suggester_selection(request, poll_id, user_id, selected=selected, num_to_select=num_to_select)

        except json.JSONDecodeError:
            messages.error(request, "Invalid JSON in request body.")

    # Get excluded members
    excluded_members = []
    if config and config.restrict_suggesting_bad_standing:
        bad_standing_memberships = book_club.memberships.filter(status=BookClubMembership.Status.BAD).select_related(
            "user"
        )
        excluded_members = [m.user for m in bad_standing_memberships]

    # Calculate constraints
    num_eligible = len(eligible_members)
    num_requested = config.poll_suggestor_x or 0
    has_shortage = num_eligible < num_requested
    num_to_select = min(num_eligible, num_requested)
    suggestions_per_member = math.ceil(num_requested / num_to_select) if has_shortage and num_to_select > 0 else 1

    # Get current session state
    selected_member_ids = _get_selected_suggesters(request, poll_id)
    selection_mode = _get_selection_mode(request, poll_id)

    # Calculate books per member for manual mode based on current selection
    books_per_member = 1
    if selection_mode == "manual" and len(selected_member_ids) > 0:
        books_per_member = math.ceil(num_requested / len(selected_member_ids))

    # Return full template for DataStar merging
    return TemplateResponse(
        request,
        "core/poll_select_suggesters.html",
        {
            "book_club": book_club,
            "poll": poll,
            "config": config,
            "form": PollSuggesterSelectionForm(max_members=num_to_select),
            "eligible_members": eligible_members,
            "excluded_members": excluded_members,
            "num_to_select": num_to_select,
            "num_requested": num_requested,
            "has_shortage": has_shortage,
            "suggestions_per_member": suggestions_per_member,
            "selected_member_ids": selected_member_ids,
            "selection_mode": selection_mode,
            "books_per_member": books_per_member,
            **_draw_context(eligible_members, _get_excluded_from_draw(request, poll_id), num_requested),
        },
    )


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_draw_toggle_view(
    request: HttpRequest,
    book_club_id: UUID,
    poll_id: UUID,
    user_id: str,
) -> TemplateResponse:
    """Put a member in or take them out of the random draw (wheel and one-click pick).

    Expects JSON body with {"included": true/false}.
    Returns full poll_select_suggesters template for DataStar merging.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    poll = get_object_or_404(BookClubPoll, id=poll_id, book_club=book_club)

    config = book_club.get_configuration()
    if not config or config.poll_suggestor_type != BookClubConfiguration.PollSuggesterType.PICK_X:
        messages.error(request, "This book poll does not require member selection.")
        return TemplateResponse(request, "core/poll_select_suggesters.html", {"book_club": book_club, "poll": poll})

    eligible_members = _get_eligible_members_for_poll(book_club)
    eligible_user_ids = {str(user.id) for user in eligible_members}

    if user_id not in eligible_user_ids:
        messages.error(request, "Selected user is not eligible for this book poll.")
    else:
        try:
            included = json.loads(request.body).get("included")
        except json.JSONDecodeError:
            messages.error(request, "Invalid JSON in request body.")
        else:
            if not isinstance(included, bool):
                messages.error(request, "'included' must be a boolean value.")
            else:
                excluded_ids = [i for i in _get_excluded_from_draw(request, poll_id) if i != user_id]
                if not included:
                    excluded_ids.append(user_id)
                _set_excluded_from_draw(request, poll_id, excluded_ids)

    excluded_members = []
    if config.restrict_suggesting_bad_standing:
        bad_standing_memberships = book_club.memberships.filter(status=BookClubMembership.Status.BAD).select_related(
            "user"
        )
        excluded_members = [m.user for m in bad_standing_memberships]

    num_eligible = len(eligible_members)
    num_requested = config.poll_suggestor_x or 0
    has_shortage = num_eligible < num_requested
    num_to_select = min(num_eligible, num_requested)
    suggestions_per_member = math.ceil(num_requested / num_to_select) if has_shortage and num_to_select > 0 else 1

    selected_member_ids = _get_selected_suggesters(request, poll_id)
    selection_mode = _get_selection_mode(request, poll_id)
    books_per_member = 1
    if selection_mode == "manual" and len(selected_member_ids) > 0:
        books_per_member = math.ceil(num_requested / len(selected_member_ids))

    return TemplateResponse(
        request,
        "core/poll_select_suggesters.html",
        {
            "book_club": book_club,
            "poll": poll,
            "config": config,
            "form": PollSuggesterSelectionForm(max_members=num_to_select),
            "eligible_members": eligible_members,
            "excluded_members": excluded_members,
            "num_to_select": num_to_select,
            "num_requested": num_requested,
            "has_shortage": has_shortage,
            "suggestions_per_member": suggestions_per_member,
            "selected_member_ids": selected_member_ids,
            "selection_mode": selection_mode,
            "books_per_member": books_per_member,
            **_draw_context(eligible_members, _get_excluded_from_draw(request, poll_id), num_requested),
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def poll_manage_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Render the poll management page for adding/managing options.

    Shows poll information and interface to add book options.
    Accessible to admins and poll owners (suggesters).
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    user = request.user
    membership = get_object_or_404(BookClubMembership, user=user, book_club=book_club)

    # Check if user can manage polls (admins and managers - role-based check)
    can_manage = membership.is_admin or membership.is_manager

    # Get the poll with prefetched options
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    # Check if user is poll owner
    is_owner = poll.owned_by_user == user

    # Only users with poll management permission or poll owners can access this view
    if not (can_manage or is_owner):
        messages.error(request, "You don't have permission to manage this book poll.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Format the current poll times for datetime-local input
    # The input expects a naive datetime string in the format YYYY-MM-DDTHH:MM
    # Convert to user's local timezone before formatting (times are stored in UTC)
    current_open_time = timezone.localtime(poll.poll_opens_at).strftime("%Y-%m-%dT%H:%M")
    current_close_time = timezone.localtime(poll.poll_closes_at).strftime("%Y-%m-%dT%H:%M")

    # Get configuration for PICK_X display
    config = book_club.get_configuration()
    selected_suggesters = poll.selected_suggestors.all() if config else []
    suggestions_per_member = poll.get_suggestions_per_member()

    # Create list of (option, form) tuples for template iteration
    options_with_forms = [
        (
            option,
            PollOptionEditForm(
                initial={
                    "title": option.book.title,
                    "author": option.book.author,
                    "url": option.book.url,
                    "note": option.note,
                }
            ),
        )
        for option in poll.options.all()
    ]

    return TemplateResponse(
        request,
        "core/poll_manage.html",
        {
            "book_club": book_club,
            "poll": poll,
            "can_manage": can_manage,
            "option_form": PollOptionForm(),
            "options_with_forms": options_with_forms,
            "closing_time_form": PollUpdateTimesForm(
                initial={
                    "poll_opens_at": current_open_time,
                    "poll_closes_at": current_close_time,
                }
            ),
            "current_utc_time": timezone.now(),
            "is_closed": poll.is_closed(),
            "is_active": poll.is_active(),
            "is_accepting_suggestions": poll.is_accepting_suggestions(),
            "has_started": poll.has_started(),
            "config": config,
            "selected_suggesters": selected_suggesters,
            "suggestions_per_member": suggestions_per_member,
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def poll_update_closing_time_view(
    request: HttpRequest,
    book_club_id: UUID,
    poll_id: UUID,
) -> TemplateResponse | HttpResponse:
    """Handle updating a poll's opening and closing times via datastar.

    Validates the new times, updates the poll, and returns the updated
    poll details partial with a fresh form.
    Accessible to admins and poll owners during suggestion phase.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    user = request.user
    membership = get_object_or_404(BookClubMembership, user=user, book_club=book_club)
    poll = get_object_or_404(
        BookClubPoll,
        id=poll_id,
        book_club=book_club,
    )

    # Check if user can manage polls or is poll owner (role-based check)
    can_manage = membership.is_admin or membership.is_manager
    is_owner = poll.owned_by_user == user

    # Only users with poll management permission or poll owners can update times
    if not (can_manage or is_owner):
        messages.error(request, "You don't have permission to update this book poll.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Only allow updating times during suggestion phase (before poll opens)
    if not poll.is_accepting_suggestions():
        messages.error(request, "Cannot update times once the book poll has started.")
        return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)

    form = PollUpdateTimesForm(request.POST)

    if form.is_valid():
        new_open_time = form.cleaned_data["poll_opens_at"]
        new_close_time = form.cleaned_data["poll_closes_at"]

        poll.poll_opens_at = new_open_time
        poll.poll_closes_at = new_close_time
        poll.save(update_fields=["poll_opens_at", "poll_closes_at"])

        messages.success(
            request,
            f"Book poll times updated: Opens {timezone.localtime(new_open_time).strftime('%Y-%m-%d %H:%M')}, "
            f"Closes {timezone.localtime(new_close_time).strftime('%Y-%m-%d %H:%M')}",
        )

        # Clear the form for next update (convert to user's local timezone)
        form = PollUpdateTimesForm(
            initial={
                "poll_opens_at": timezone.localtime(new_open_time).strftime("%Y-%m-%dT%H:%M"),
                "poll_closes_at": timezone.localtime(new_close_time).strftime("%Y-%m-%dT%H:%M"),
            }
        )

        # Refetch the poll to get updated data
        poll = get_object_or_404(
            BookClubPoll,
            id=poll_id,
            book_club=book_club,
        )

    # Get configuration for PICK_X display
    config = book_club.get_configuration()
    selected_suggesters = poll.selected_suggestors.all() if config else []
    suggestions_per_member = poll.get_suggestions_per_member()

    # Return full page template - datastar will morph only changed elements
    context = {
        "book_club": book_club,
        "poll": poll,
        "can_manage": can_manage,
        "option_form": PollOptionForm(),
        "closing_time_form": form,
        "current_utc_time": timezone.now(),
        "is_closed": poll.is_closed(),
        "is_active": poll.is_active(),
        "is_accepting_suggestions": poll.is_accepting_suggestions(),
        "has_started": poll.has_started(),
        "config": config,
        "selected_suggesters": selected_suggesters,
        "suggestions_per_member": suggestions_per_member,
    }

    return TemplateResponse(request, "core/poll_manage.html", context)


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def add_poll_option_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> TemplateResponse | HttpResponse:
    """Handle adding a poll option via datastar.

    Validates the form, creates the book and poll option, and returns
    an updated options list fragment with a cleared form.

    Permission is checked based on the book club's poll suggester configuration.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    form = PollOptionForm(request.POST)

    # Get the poll with prefetched options
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    # Check if poll is accepting suggestions (before voting opens)
    if not poll.is_accepting_suggestions():
        if poll.is_closed():
            messages.error(request, "Cannot add options to a closed book poll.")
        else:
            messages.error(request, "Cannot add options once voting has started.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Check if user can add option (based on configuration)
    # A member held back only by "rate the current book" can suggest by promising to finish it
    needs_promise = poll.can_user_add_option_with_promise(request.user)  # type: ignore[arg-type]
    if needs_promise and request.POST.get("promise_to_finish") != "on":
        current_title = book_club.current_book.title if book_club.current_book else "the current book"
        messages.error(request, f"Tick the box promising to finish {current_title} to suggest before you've rated it.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)
    if not needs_promise and not poll.can_user_add_option(request.user):  # type: ignore[arg-type]
        messages.error(request, "You do not have permission to add options to this book poll.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    if form.is_valid():
        # Save the promise with the suggestion, so neither is kept without the other
        with transaction.atomic():
            if needs_promise:
                book_club.promise_to_finish_current_book(request.user)  # type: ignore[arg-type]
            # Get the next option index
            existing_options = poll.options.all()
            next_index = existing_options.count() + 1

            # Create book and poll option
            book = Book.objects.create(
                title=form.cleaned_data["title"],
                author=form.cleaned_data["author"],
                url=form.cleaned_data["url"],
                open_library_key=form.cleaned_data.get("open_library_key") or "",
                cover_id=form.cleaned_data.get("cover_id"),
                page_count=form.cleaned_data.get("page_count"),
                first_publish_year=form.cleaned_data.get("first_publish_year"),
            )
            config = book_club.get_configuration()
            BookClubPollOption.objects.create(
                poll=poll,
                book=book,
                option_index=next_index,
                added_by_user=request.user,
                note=form.cleaned_data["note"].strip() if config and config.allow_suggestion_notes else "",
            )

        messages.success(request, f"Added '{book.title}' to the book poll!")

        # Clear the form for next entry
        form = PollOptionForm()

    # Always redirect to poll detail page after adding an option
    # The detail page has a separate "Manage Poll" button for admins to access the manage page
    # Note: success message already set at line 421
    return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)


def _calculate_rcv_finishing_order(rcv_result: RCVResult) -> dict[UUID, int]:
    """Derive each option's RCV finishing position from the round-by-round result.

    The winner finishes 1st. Any other option still standing in the deciding round
    finishes next, ordered by its vote count there - these are the runners-up, and they
    are never eliminated, so they must be placed explicitly rather than falling through
    to the eliminated ordering below. Everyone else finishes in REVERSE elimination
    order: the last option eliminated placed highest among them.

    Args:
        rcv_result: The poll's RCV round-by-round result.

    Returns:
        Dict mapping option id to 0-based finishing position (0 = winner).
    """
    finishing_order: dict[UUID, int] = {}
    position = 0
    if rcv_result.winner_option_id:
        finishing_order[rcv_result.winner_option_id] = position
        position += 1

    # Runners-up: still in contention when the poll was decided, so they out-place
    # everyone who was eliminated along the way.
    if rcv_result.rounds:
        final_round = rcv_result.rounds[-1]
        runners_up = sorted(
            (option_id for option_id in final_round.vote_counts if option_id not in finishing_order),
            key=lambda option_id: -final_round.vote_counts[option_id],
        )
        for option_id in runners_up:
            finishing_order[option_id] = position
            position += 1

    for round_result in reversed(rcv_result.rounds):
        if round_result.eliminated_option_id and round_result.eliminated_option_id not in finishing_order:
            finishing_order[round_result.eliminated_option_id] = position
            position += 1
    return finishing_order


def _calculate_option_statistics(
    poll: BookClubPoll,
    winner: BookClubPollOption | None,
    total_votes: int,
    rcv_result: RCVResult | None = None,
) -> list[dict]:
    """Calculate comprehensive vote statistics for all poll options.

    For ranked-choice polls, options are ordered by RCV finishing order (winner first,
    then reverse elimination order) rather than first-choice votes, since first-choice
    votes do not determine an RCV winner and can tie across the top options. Each option
    also gets its final-round vote count/percentage (None for options eliminated before
    the deciding round).

    For standard (single-choice) polls, behavior is unchanged: sorted by first-choice
    votes descending, then by option_index.

    Args:
        poll: The poll to calculate statistics for.
        winner: The winning option (if any).
        total_votes: Total number of votes cast.
        rcv_result: The poll's RCV round-by-round result. Required to compute
            RCV-specific ordering and final-round figures; ignored for standard polls.

    Returns:
        List of dictionaries containing option statistics, ordered as described above.
    """
    is_ranked_choice = poll.voting_type == BookClubPoll.VotingType.RANKED_CHOICE and rcv_result is not None

    finishing_order: dict[UUID, int] = {}
    final_round_votes: dict[UUID, int] = {}
    final_round_total_active_votes = 0
    if is_ranked_choice and rcv_result:
        finishing_order = _calculate_rcv_finishing_order(rcv_result)
        if rcv_result.rounds:
            final_round = rcv_result.rounds[-1]
            final_round_votes = dict(final_round.vote_counts)
            final_round_total_active_votes = final_round.total_active_votes

    option_stats = []

    for option in poll.options.all():
        # Count votes at rank 1 (first choice)
        first_choice_count = option.vote_options.filter(rank=1).count()
        first_choice_percentage = (first_choice_count / total_votes * 100) if total_votes > 0 else 0

        # Get vote breakdown by rank
        vote_breakdown = option.get_vote_breakdown()

        final_votes = None
        final_percentage = None
        if is_ranked_choice and option.id in final_round_votes:
            final_votes = final_round_votes[option.id]
            final_percentage = (
                (final_votes / final_round_total_active_votes * 100) if final_round_total_active_votes > 0 else 0
            )

        option_stats.append(
            {
                "option": option,
                "first_choice_votes": first_choice_count,
                "first_choice_percentage": first_choice_percentage,
                "vote_breakdown": vote_breakdown,
                "is_winner": winner and option.id == winner.id,
                "final_votes": final_votes,
                "final_percentage": final_percentage,
            }
        )

    if is_ranked_choice:
        # Sort by RCV finishing order. Any option missing from the RCV data (shouldn't
        # normally happen) sorts last, ordered by option_index.
        option_stats.sort(
            key=lambda x: (
                finishing_order.get(x["option"].id, len(finishing_order)),
                x["option"].option_index,
            )
        )
    else:
        # Sort by first choice votes descending, then by option_index
        option_stats.sort(key=lambda x: (-x["first_choice_votes"], x["option"].option_index))

    return option_stats


def _build_borda_points_data(
    borda_points: RCVBordaPoints | None,
    options_by_id: dict,
) -> dict | None:
    """Build template-friendly borda points data."""
    if not borda_points:
        return None

    return {
        "option_points": sorted(
            [
                {
                    "option": options_by_id.get(opt_id),
                    "points": pts,
                    "rank_breakdown": borda_points.option_rank_breakdown.get(opt_id, {}),
                }
                for opt_id, pts in borda_points.option_points.items()
                if opt_id in options_by_id
            ],
            key=lambda x: -x["points"],  # type: ignore[operator]  # Sort by points descending
        ),
        "total_books": borda_points.total_books,
        "tiebreaker_used": borda_points.tiebreaker_used,
    }


def _build_rcv_template_data(poll: BookClubPoll, rcv_result: RCVResult) -> dict:
    """Convert RCV round data to template-friendly format.

    Args:
        poll: The poll with options
        rcv_result: RCVResult from calculate_ranked_choice_rounds()

    Returns:
        Dictionary with rounds data and metadata for template rendering
    """
    options_by_id = {opt.id: opt for opt in poll.options.all()}
    users_by_id = {user.id: user for user in User.objects.filter(id__in=_extract_voter_ids(rcv_result))}

    rounds_data = []
    for round_result in rcv_result.rounds:
        # Sort vote counts by votes descending
        sorted_counts = sorted(round_result.vote_counts.items(), key=lambda x: -x[1])

        # Find tied options if this was a tie-break round
        tied_options = []
        tie_break_context = ""
        if round_result.is_tie_break:
            # Group options by vote count to find ties
            vote_count_groups: dict[int, list] = {}
            for opt_id, count in round_result.vote_counts.items():
                vote_count_groups.setdefault(count, []).append(opt_id)

            # Find the relevant tied group (eliminated or all tied for winner)
            if round_result.eliminated_option_id:
                # For elimination: find options tied at the lowest vote count
                min_votes = min(round_result.vote_counts.values())
                tied_options = [
                    options_by_id.get(opt_id)
                    for opt_id in vote_count_groups.get(min_votes, [])
                    if opt_id in options_by_id
                ]
                if len(tied_options) > 1:
                    vote_word = "vote" if min_votes == 1 else "votes"
                    if round_result.borda_points and round_result.borda_points.tiebreaker_used:
                        tie_break_context = (
                            f"{len(tied_options)} books were tied with {min_votes} {vote_word} each. "
                            "The book with the fewest total points was eliminated."
                        )
                    else:
                        tie_break_context = (
                            f"{len(tied_options)} books were tied with {min_votes} {vote_word} each. "
                            "Points were also tied; the book added earliest was eliminated."
                        )
            elif round_result.winner_option_id:
                # For winner: all remaining options were tied
                tied_vote_count = next(iter(round_result.vote_counts.values()), 0)
                tied_options = [
                    options_by_id.get(opt_id) for opt_id in round_result.vote_counts if opt_id in options_by_id
                ]
                if len(tied_options) > 1:
                    if round_result.borda_points and round_result.borda_points.tiebreaker_used:
                        tie_break_context = (
                            f"All {len(tied_options)} remaining books were tied with {tied_vote_count} "
                            f"vote{'s' if tied_vote_count != 1 else ''} each. "
                            "The book with the most total points was declared the winner."
                        )
                    else:
                        tie_break_context = (
                            f"All {len(tied_options)} remaining books were tied with {tied_vote_count} "
                            f"vote{'s' if tied_vote_count != 1 else ''} each. "
                            "Points were also tied; the book added earliest was declared the winner."
                        )

        borda_points_data = _build_borda_points_data(round_result.borda_points, options_by_id)

        round_data = {
            "round_number": round_result.round_number,
            "vote_counts": [
                {
                    "option": options_by_id.get(opt_id),
                    "votes": count,
                    "percentage": (count / round_result.total_active_votes * 100)
                    if round_result.total_active_votes > 0
                    else 0,
                }
                for opt_id, count in sorted_counts
                if opt_id in options_by_id
            ],
            "eliminated_option": options_by_id.get(round_result.eliminated_option_id),
            "winner_option": options_by_id.get(round_result.winner_option_id),
            "transfers": [
                {
                    "to_option": options_by_id.get(t.to_option_id),
                    "vote_count": t.vote_count,
                    "voters": [users_by_id.get(uid) for uid in t.voter_ids if uid in users_by_id],
                }
                for t in round_result.transfers
            ],
            "is_tie_break": round_result.is_tie_break,
            "tie_break_context": tie_break_context,
            "tied_options": [opt for opt in tied_options if opt],
            "majority_threshold": round_result.majority_threshold,
            "total_active_votes": round_result.total_active_votes,
            "borda_points": borda_points_data,
        }
        rounds_data.append(round_data)

    return {
        "rounds": rounds_data,
        "total_ballots": rcv_result.total_ballots,
        "exhausted_ballots": rcv_result.exhausted_ballots,
        "total_rounds": len(rounds_data),
    }


def _extract_voter_ids(rcv_result: RCVResult) -> set:
    """Extract all voter IDs from RCV result for batch querying."""
    voter_ids = set()
    for round_result in rcv_result.rounds:
        for transfer in round_result.transfers:
            voter_ids.update(transfer.voter_ids)
    return voter_ids


def _get_rcv_result_and_rounds_data(poll: BookClubPoll) -> tuple[RCVResult | None, dict | None]:
    """Calculate RCV results for closed ranked-choice polls, once, for reuse.

    Both the winner and the option statistics table need the same RCV result (the
    winner and the table's sort order/final-round figures must agree with each other
    and with the round-by-round visualization), so this is computed here a single time
    instead of once per consumer.

    Args:
        poll: The poll to calculate RCV results for.

    Returns:
        A tuple of (raw RCVResult, template-friendly rounds data). Both are None unless
        the poll is closed, ranked-choice, and has votes.
    """
    if not poll.is_closed() or poll.voting_type != BookClubPoll.VotingType.RANKED_CHOICE:
        return None, None
    rcv_result = poll.calculate_ranked_choice_rounds()
    if not rcv_result:
        return None, None
    return rcv_result, _build_rcv_template_data(poll, rcv_result)


def _determine_winner(poll: BookClubPoll, rcv_result: RCVResult | None) -> BookClubPollOption | None:
    """Determine a closed poll's winning option.

    For ranked-choice polls, the winner is derived from the given RCV result rather than
    a separate call to `poll.calculate_winner()`. `poll.calculate_winner()` would return
    the same option (it delegates to the same round-by-round algorithm), but reusing the
    already-computed result avoids running that calculation a second time for the same
    poll, since the option statistics table and round-by-round breakdown already need it.

    Args:
        poll: The closed poll to determine a winner for.
        rcv_result: The poll's RCV round-by-round result (ranked-choice polls only; unused
            for standard polls).

    Returns:
        The winning option, or None if there were no votes.
    """
    if poll.voting_type != BookClubPoll.VotingType.RANKED_CHOICE:
        return poll.calculate_winner()
    if not rcv_result or not rcv_result.winner_option_id:
        return None
    return next((option for option in poll.options.all() if option.id == rcv_result.winner_option_id), None)


def _build_winner_rationale(rcv_rounds_data: dict | None, winner: BookClubPollOption | None) -> dict | None:
    """Build a short explanation of how the ranked-choice winner won, for the winner card.

    Omitted entirely for a straight first-round majority win (a single round, no
    tie-break) - that outcome doesn't need explaining. Otherwise describes which round
    decided it, and appends the existing tie-break explanation when that round was a
    tie-break.

    Args:
        rcv_rounds_data: Template-friendly RCV round data, or None for non-RCV/open polls.
        winner: The poll's winning option, or None.

    Returns:
        A dict with round_number, total_rounds, is_tie_break, and tie_break_context, or
        None if no rationale is warranted.
    """
    if not rcv_rounds_data or not winner:
        return None

    deciding_round = next(
        (
            round_data
            for round_data in rcv_rounds_data["rounds"]
            if round_data["winner_option"] and round_data["winner_option"].id == winner.id
        ),
        None,
    )
    if not deciding_round:
        return None

    total_rounds = rcv_rounds_data["total_rounds"]
    if total_rounds == 1 and not deciding_round["is_tie_break"]:
        return None

    return {
        "round_number": deciding_round["round_number"],
        "total_rounds": total_rounds,
        "is_tie_break": deciding_round["is_tie_break"],
        "tie_break_context": deciding_round["tie_break_context"],
    }


def _get_suggester_membership(winner: BookClubPollOption | None, book_club: BookClub) -> BookClubMembership | None:
    """Get the membership of the poll winner's suggester for promotion UI.

    Returns the membership for non-admin-controlled clubs where the winner has a suggester
    who is still a member. Returns None if no suggester, admin-controlled, or not a member.
    The template should check is_manager/is_admin to determine button state.
    """
    if not winner or not winner.added_by_user:
        return None

    config = book_club.get_configuration()
    if not config or config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.ADMIN_CONTROLLED:
        return None

    try:
        return BookClubMembership.objects.get(user=winner.added_by_user, book_club=book_club)
    except BookClubMembership.DoesNotExist:
        return None  # Suggester no longer a member


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def poll_detail_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Render the poll detail page with all book options.

    Shows poll information, all book options, and voting interface.
    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    back_url, back_text = resolve_back_navigation(
        request, book_club, book_club_id, POLL_DETAIL_BACK_NAVIGATION, "books"
    )
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )
    user = request.user

    # Process poll status transitions (draft→active/canceled, active→closed)
    BookClubPoll.objects.filter(book_club=book_club).process_status_transitions()

    # Get the poll with appropriate prefetch based on status
    # Use enhanced prefetch for closed polls to display comprehensive vote results
    poll_base = get_object_or_404(BookClubPoll, id=poll_id, book_club=book_club)
    if poll_base.is_closed():
        poll = get_object_or_404(
            BookClubPoll.objects.with_vote_statistics(),
            id=poll_id,
            book_club=book_club,
        )
    else:
        poll = get_object_or_404(
            BookClubPoll.objects.with_options(),
            id=poll_id,
            book_club=book_club,
        )

    # Check if user has voted
    has_voted = poll.has_user_voted(user)
    user_vote = poll.get_user_vote(user) if has_voted else None

    # Get ranked options if user has voted
    user_ranked_options = user_vote.get_ranked_options() if user_vote else []

    # Calculate RCV round-by-round data once (ranked-choice, closed polls only) and reuse
    # it below for both the winner and the option statistics table, instead of running
    # the RCV algorithm twice.
    rcv_result, rcv_rounds_data = _get_rcv_result_and_rounds_data(poll)

    # Calculate winner if poll is closed. For ranked-choice polls, derive the winner from
    # that same RCV result so the trophy, the table's sort order, and the round-by-round
    # breakdown always agree with each other.
    winner = _determine_winner(poll, rcv_result) if poll.is_closed() else None

    # Get suggester membership for promotion UI (only admins can promote)
    suggester_membership = _get_suggester_membership(winner, book_club)

    # Calculate vote statistics for closed polls with a winner
    winner_votes = None
    total_votes = None
    winner_percentage = None
    if winner and poll.is_closed():
        # Get total votes cast in the poll
        total_votes = poll.votes.count()

        # Count first-choice votes for the winner (consistent across both voting types)
        if total_votes > 0:
            winner_option = (
                poll.options.filter(id=winner.id)
                .annotate(vote_count=Count("vote_options", filter=Q(vote_options__rank=1)))
                .first()
            )

            if winner_option:
                winner_votes = winner_option.vote_count
                winner_percentage = (winner_votes / total_votes) * 100 if winner_votes else 0

    # Prepare comprehensive vote results (only for closed polls)
    option_stats = []
    if poll.is_closed():
        # Get total votes if not already calculated
        if total_votes is None:
            total_votes = poll.votes.count()

        option_stats = _calculate_option_statistics(poll, winner, total_votes, rcv_result)

    # Explain HOW the ranked-choice winner won, for display on the winner card.
    winner_rationale = _build_winner_rationale(rcv_rounds_data, winner)

    # Check voting eligibility
    # Type assertion: we know user is User since @login_required
    can_vote, voting_ineligibility_reason = book_club.can_user_vote(user)  # type: ignore[arg-type]
    # Members held back only by "rate the current book" can vote by promising to finish it
    can_promise = book_club.can_user_vote_with_promise(user)  # type: ignore[arg-type]

    # Create vote form for active polls where user hasn't voted
    # Type assertion: we know user is User since @login_required
    vote_form = (
        VoteForm(poll=poll, user=user)  # type: ignore[arg-type]
        if poll.is_active() and not has_voted and (can_vote or can_promise)
        else None
    )

    # Check if user can add options
    # Type assertion: we know user is User since @login_required
    can_add_option = poll.can_user_add_option(user)  # type: ignore[arg-type]
    # Members held back only by "rate the current book" can suggest by promising to finish it
    can_promise_to_suggest = poll.can_user_add_option_with_promise(user)  # type: ignore[arg-type]
    option_form = PollOptionForm() if can_add_option or can_promise_to_suggest else None

    # Get user's suggestions for PICK_X polls during suggestion phase
    user_suggestions = []
    suggestions_with_forms = []
    if poll.is_accepting_suggestions():
        # Type assertion: we know user is User since @login_required
        user_suggestions = list(poll.options.filter(added_by_user=user))  # type: ignore[arg-type]
        suggestions_with_forms = [
            (
                suggestion,
                PollOptionEditForm(
                    initial={
                        "title": suggestion.book.title,
                        "author": suggestion.book.author,
                        "url": suggestion.book.url,
                        "note": suggestion.note,
                    }
                ),
            )
            for suggestion in user_suggestions
        ]

    # Get book club configuration
    config = book_club.get_configuration()

    # Votes cast on a promise to finish the current book, called out so members can check them
    promised_votes = poll.get_promised_votes()

    # Role-based check to avoid superuser bypass
    can_manage = membership.is_admin or membership.is_manager

    # For PICK_X polls with no selected members, redirect poll managers to selection page
    if (
        config
        and config.poll_suggestor_type == BookClubConfiguration.PollSuggesterType.PICK_X
        and not poll.selected_suggestors.exists()
        and poll.is_accepting_suggestions()
        and can_manage
    ):
        messages.info(request, "Please select members to suggest books for this book poll.")
        return redirect("poll_select_suggesters", book_club_id=book_club.id, poll_id=poll.id)

    return TemplateResponse(
        request,
        "core/poll_detail.html",
        {
            "book_club": book_club,
            "poll": poll,
            "back_url": back_url,
            "back_text": back_text,
            "can_manage": can_manage,
            "membership": membership,
            "status_choices": BookClubMembership.Status,
            "has_voted": has_voted,
            "user_vote": user_vote,
            "user_ranked_options": user_ranked_options,
            "is_active": poll.is_active(),
            "is_closed": poll.is_closed(),
            "is_accepting_suggestions": poll.is_accepting_suggestions(),
            "has_started": poll.has_started(),
            "winner": winner,
            "winner_votes": winner_votes,
            "total_votes": total_votes,
            "winner_percentage": winner_percentage,
            "vote_form": vote_form,
            "is_editing": False,
            "can_vote": can_vote,
            "can_promise": can_promise,
            "promised_votes": promised_votes,
            "promised_voter_ids": {promised.user.id for promised in promised_votes},
            "voting_ineligibility_reason": voting_ineligibility_reason,
            "can_add_option": can_add_option,
            "can_promise_to_suggest": can_promise_to_suggest,
            "option_form": option_form,
            "config": config,
            "user_suggestions": user_suggestions,
            "suggestions_with_forms": suggestions_with_forms,
            "option_stats": option_stats,
            "rcv_rounds_data": rcv_rounds_data,
            "winner_rationale": winner_rationale,
            "book_pending_rating_closure": book_club.get_book_pending_rating_closure(),
            "suggester_membership": suggester_membership,
        },
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def poll_vote_edit_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Render the poll detail page in editing mode to change an existing vote.

    Shows poll information with the voting form pre-populated with the user's current vote.
    Only accessible to members who have already voted in an active poll.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )
    user = request.user

    # Get the poll with prefetched options
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    # Validate poll is active
    if not poll.is_active():
        messages.error(request, "This book poll is closed and votes can no longer be changed.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Check if user has voted
    if not poll.has_user_voted(user):
        messages.warning(request, "You have not voted in this book poll yet.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Get user's existing vote
    user_vote = poll.get_user_vote(user)
    user_ranked_options = user_vote.get_ranked_options() if user_vote else []

    # Check voting eligibility
    can_vote, voting_ineligibility_reason = book_club.can_user_vote(user)  # type: ignore[arg-type]
    can_promise = book_club.can_user_vote_with_promise(user)  # type: ignore[arg-type]

    # Create vote form pre-populated with existing vote
    vote_form = VoteForm(poll=poll, user=user) if can_vote or can_promise else None  # type: ignore[arg-type]

    # Get book club configuration
    config = book_club.get_configuration()

    # Role-based check to avoid superuser bypass
    can_manage = membership.is_admin or membership.is_manager

    return TemplateResponse(
        request,
        "core/poll_detail.html",
        {
            "book_club": book_club,
            "poll": poll,
            "can_manage": can_manage,
            "membership": membership,
            "status_choices": BookClubMembership.Status,
            "has_voted": True,
            "user_vote": user_vote,
            "user_ranked_options": user_ranked_options,
            "is_active": poll.is_active(),
            "is_closed": poll.is_closed(),
            "is_accepting_suggestions": poll.is_accepting_suggestions(),
            "has_started": poll.has_started(),
            "winner": None,
            "winner_votes": None,
            "total_votes": None,
            "winner_percentage": None,
            "vote_form": vote_form,
            "is_editing": True,
            "can_vote": can_vote,
            "can_promise": can_promise,
            "voting_ineligibility_reason": voting_ineligibility_reason,
            "can_add_option": False,
            "option_form": None,
            "config": config,
            "user_suggestions": [],
        },
    )


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def poll_vote_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Handle poll vote submission.

    Creates or updates a user's vote and returns updated poll state.
    The create_vote method handles replacing existing votes automatically.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    user = request.user

    # Get the poll with prefetched options
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    # Validate poll is active
    if not poll.is_active():
        messages.error(request, "This book poll is closed and no longer accepting votes.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Check voting eligibility
    # Type assertion: we know user is User since @login_required
    can_vote, reason = book_club.can_user_vote(user)  # type: ignore[arg-type]
    # A member held back only by "rate the current book" can vote by promising to finish it
    needs_promise = not can_vote and book_club.can_user_vote_with_promise(user)  # type: ignore[arg-type]
    if needs_promise and request.POST.get("promise_to_finish") != "on":
        current_title = book_club.current_book.title if book_club.current_book else "the current book"
        messages.error(request, f"Tick the box promising to finish {current_title} to vote before you've rated it.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)
    if not can_vote and not needs_promise:
        messages.error(request, f"You are not eligible to vote. {reason}")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Process the vote
    # Type assertion: we know user is User since @login_required
    form = VoteForm(request.POST, poll=poll, user=user)  # type: ignore[arg-type]

    if form.is_valid():
        # Get the option ranks from the form
        option_ranks = form.get_option_ranks()

        # Create or update the vote (create_vote handles deletion of existing vote)
        try:
            has_voted = poll.has_user_voted(user)
            with transaction.atomic():
                # Save the promise first so the vote is marked as resting on it
                if needs_promise:
                    book_club.promise_to_finish_current_book(user)  # type: ignore[arg-type]
                BookClubPollVote.objects.create_vote(poll=poll, user=user, option_ranks=option_ranks)

            # Track vote submission
            with posthog.new_context():
                posthog.identify_context(str(user.id))
                posthog.capture(
                    "poll_vote_submitted",
                    properties={
                        "book_club_id": str(book_club.id),
                        "book_club_name": book_club.name,
                        "poll_id": str(poll.id),
                        "voting_type": poll.voting_type,
                        "is_update": has_voted,
                        "options_ranked": len(option_ranks),
                    },
                )

            if has_voted:
                messages.success(request, "Your vote has been updated!")
            else:
                messages.success(request, "Your vote has been recorded!")
        except ValueError as e:
            messages.error(request, str(e))
            return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

        # Redirect back to poll detail to show updated state
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Form invalid - show errors
    for field, errors in form.errors.items():
        for error in errors:
            messages.error(request, f"{field}: {error}")

    return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)


@require_POST
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_finalize_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Finalize a closed poll by setting the winner as the current book.

    Only accessible to admins. The poll must be closed and have a winner.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    user = request.user

    # Get the poll
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )

    # Validate poll is closed
    if not poll.is_closed():
        messages.error(request, "This book poll is still active and cannot be finalized yet.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Set winner as current book
    try:
        winner_option, was_set = poll.set_winner_as_current_book(set_by_user=user)
        if was_set and winner_option:
            # Track poll finalization
            with posthog.new_context():
                posthog.identify_context(str(user.id))
                posthog.capture(
                    "poll_finalized",
                    properties={
                        "book_club_id": str(book_club.id),
                        "book_club_name": book_club.name,
                        "poll_id": str(poll.id),
                        "winning_book_id": str(winner_option.book.id),
                        "winning_book_title": winner_option.book.title,
                        "total_votes": poll.votes.count(),
                    },
                )

            messages.success(
                request,
                f"'{winner_option.book.title}' has been set as the current book for {book_club.name}!",
            )
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)
    except PermissionError as e:
        messages.error(request, str(e))
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Stay on the poll detail page
    return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)


@require_POST
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_cancel_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Cancel an active or draft poll (admin only).

    Only accessible to admins. The poll must be DRAFT or ACTIVE.
    Cannot cancel CLOSED or already CANCELLED polls.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Get the poll
    poll = get_object_or_404(
        BookClubPoll,
        id=poll_id,
        book_club=book_club,
    )

    # Validate poll can be canceled
    if poll.is_closed():
        messages.error(request, "This book poll is already closed and cannot be canceled.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Cancel the poll (request.user is guaranteed to be User due to @login_required)
    try:
        poll.cancel_poll(canceled_by_user=request.user)  # type: ignore[arg-type]
        messages.success(request, "Book poll canceled successfully.")
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Redirect to book club detail page
    return redirect("book_club_detail", book_club_id=book_club.id)


@require_POST
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_close_early_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Close an active poll early (admin only).

    Only accessible to admins. The poll must be ACTIVE and have at least one vote.
    Once closed, the poll can be finalized like any normally completed poll.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Get the poll
    poll = get_object_or_404(
        BookClubPoll,
        id=poll_id,
        book_club=book_club,
    )

    # Close the poll early (request.user is guaranteed to be User due to @login_required)
    try:
        poll.close_poll_early(closed_by_user=request.user)  # type: ignore[arg-type]
        messages.success(request, "Book poll closed successfully. You can now set the winning book.")
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Redirect to poll detail page to show the winner
    return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)


@require_POST
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def poll_open_early_view(request: HttpRequest, book_club_id: UUID, poll_id: UUID) -> HttpResponse:
    """Open a draft poll early (admin only).

    Only accessible to admins. The poll must be DRAFT and have at least one option.
    Once opened, the poll can accept votes immediately.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Get the poll
    poll = get_object_or_404(
        BookClubPoll,
        id=poll_id,
        book_club=book_club,
    )

    # Open the poll early (request.user is guaranteed to be User due to @login_required)
    try:
        poll.open_poll_early(opened_by_user=request.user)  # type: ignore[arg-type]
        messages.success(request, "Book poll opened successfully. Members can now vote!")
    except ValueError as e:
        messages.error(request, str(e))
        return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)

    # Redirect to poll detail page to show voting interface
    return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)


@require_POST
@login_required
@permission_required("core.manage_polls", (BookClub, "id", "book_club_id"))
def edit_poll_option_view(
    request: HttpRequest,
    book_club_id: UUID,
    poll_id: UUID,
    option_id: UUID,
) -> TemplateResponse | HttpResponse:
    """Handle editing a poll option via datastar.

    Only allows editing if the option has not received any votes.
    Validates the form, updates the book, and returns the updated options list.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )
    option = get_object_or_404(
        BookClubPollOption,
        id=option_id,
        poll=poll,
    )

    # Check if user can manage polls (admins and managers can edit at any time)
    # Use role-based check to avoid superuser bypass of Django permissions
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)
    can_manage = membership.is_admin or membership.is_manager

    # Non-managers cannot edit once poll has started (only allow during suggestion phase)
    if not can_manage and not poll.is_accepting_suggestions():
        messages.error(request, "Cannot edit options once the book poll has started.")
        return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)

    # Non-managers cannot edit options that have received votes
    if not can_manage and option.has_votes():
        messages.error(request, "Cannot edit a book option that has already received votes.")
        return redirect("poll_manage", book_club_id=book_club.id, poll_id=poll.id)

    form = PollOptionEditForm(request.POST)

    if form.is_valid():
        # Update the book associated with this option
        book = option.book
        book.title = form.cleaned_data["title"]
        book.author = form.cleaned_data["author"]
        book.url = form.cleaned_data["url"]
        book.save(update_fields=["title", "author", "url"])

        # Notes are only editable while the club allows them; otherwise any saved note is left as is
        config = book_club.get_configuration()
        if config and config.allow_suggestion_notes:
            option.note = form.cleaned_data["note"].strip()
            option.save(update_fields=["note"])

        messages.success(request, f"Updated '{book.title}' successfully!")

        # Return just the updated option as a partial for Datastar to merge
        option_form = PollOptionEditForm(
            initial={
                "title": book.title,
                "author": book.author,
                "url": book.url,
                "note": option.note,
            }
        )

        # Determine context flags based on where the request likely came from
        # If user is the suggester, they're probably on poll_detail; if admin, could be either
        is_own_suggestion = option.added_by_user == request.user

        context = {
            "book_club": book_club,
            "poll": poll,
            "option": option,
            "option_form": option_form,
            "is_closed": poll.is_closed(),
            "show_delete": is_own_suggestion and poll.is_accepting_suggestions(),
            "show_suggester": can_manage and not is_own_suggestion,
            "config": config,
        }

        return TemplateResponse(request, "core/partials/poll_option_item.html", context)

    # Form invalid - return 400 with error message
    messages.error(request, "Failed to update book option. Please check the form and try again.")
    return HttpResponse(status=400)


@require_POST
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def delete_poll_option_view(
    request: HttpRequest,
    book_club_id: UUID,
    poll_id: UUID,
    option_id: UUID,
) -> HttpResponse:
    """Delete a poll option if user has permission.

    Only allows deletion during suggestion phase and by the user who added it.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    poll = get_object_or_404(
        BookClubPoll.objects.with_options(),
        id=poll_id,
        book_club=book_club,
    )
    option = get_object_or_404(
        BookClubPollOption,
        id=option_id,
        poll=poll,
    )

    # Only allow deletion during suggestion phase
    if not poll.is_accepting_suggestions():
        messages.error(request, "Cannot delete options once the book poll has started.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Only allow deletion by the user who added it or those with poll management permission
    # Use role-based check to avoid superuser bypass of Django permissions
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)
    can_manage = membership.is_admin or membership.is_manager
    is_owner = option.added_by_user == request.user

    if not (can_manage or is_owner):
        messages.error(request, "You don't have permission to delete this option.")
        return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)

    # Store book title for success message
    book_title = option.book.title

    # Delete the option (and the book if it's not used elsewhere)
    book = option.book
    option.delete()

    # Delete the book if it's not referenced by any other poll options
    if not BookClubPollOption.objects.filter(book=book).exists():
        book.delete()

    messages.success(request, f"Deleted '{book_title}' from the book poll.")
    return redirect("poll_detail", book_club_id=book_club.id, poll_id=poll.id)


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def poll_list_view(request: HttpRequest, book_club_id: UUID) -> HttpResponse:
    """Render the polls list page.

    Shows all closed polls for a book club ordered by close date (most recent first).
    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)

    # Get all historical (closed) polls with options and winners
    historical_polls = BookClubPoll.objects.get_poll_history_for_book_club(book_club)

    # Calculate winners and vote statistics for each poll
    polls_with_winners = []
    for poll in historical_polls:
        winner = poll.calculate_winner()
        winner_votes = None
        total_votes = None
        winner_percentage = None

        if winner:
            # Get total votes cast in the poll
            total_votes = poll.votes.count()

            # Count first-choice votes for the winner
            if total_votes > 0:
                winner_option = (
                    poll.options.filter(id=winner.id)
                    .annotate(vote_count=Count("vote_options", filter=Q(vote_options__rank=1)))
                    .first()
                )

                if winner_option:
                    winner_votes = winner_option.vote_count
                    winner_percentage = (winner_votes / total_votes) * 100 if winner_votes else 0

        polls_with_winners.append(
            {
                "poll": poll,
                "winner": winner,
                "winner_votes": winner_votes,
                "total_votes": total_votes,
                "winner_percentage": winner_percentage,
                "has_user_voted": poll.has_user_voted(request.user),
            }
        )

    # Get the most recent poll ID (polls are ordered most recent first)
    most_recent_poll_id = historical_polls[0].id if historical_polls else None

    # Use role-based check to avoid superuser bypass of Django permissions
    membership = get_object_or_404(BookClubMembership, user=request.user, book_club=book_club)
    can_manage = membership.is_admin or membership.is_manager

    return TemplateResponse(
        request,
        "core/poll_history.html",
        {
            "book_club": book_club,
            "can_manage": can_manage,
            "polls_with_winners": polls_with_winners,
            "most_recent_poll_id": most_recent_poll_id,
            "current_book": book_club.current_book,
        },
    )
