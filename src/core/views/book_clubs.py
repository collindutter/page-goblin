"""Book club views and management."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from guardian.decorators import permission_required

from core.forms import AddMemberForm, BookClubCreateForm, ManageMemberForm
from core.models import BookClub, BookClubMembership, BookClubPoll, Meeting

logger = logging.getLogger("django")

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


@require_GET
@login_required
def book_club_list_view(request: HttpRequest) -> TemplateResponse:
    """Render the book club list page.

    Shows all book clubs the authenticated user is a member of,
    with manage buttons for clubs where the user is an admin.
    """
    username = str(request.user)
    memberships = BookClubMembership.objects.for_user(username).with_book_club()

    book_clubs_data = [
        {
            "book_club": membership.book_club,
            "is_admin": membership.is_admin,
        }
        for membership in memberships
    ]

    return TemplateResponse(
        request,
        "core/book_club_list.html",
        {"book_clubs": book_clubs_data},
    )


@require_GET
@login_required
@permission_required("core.view_book_club", (BookClub, "id", "book_club_id"))
def book_club_detail_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the book club detail page.

    Shows configuration, members, active poll, current book, and admin information for a specific book club.
    Only accessible to members of the book club.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )

    book_club_with_config = BookClub.objects.with_configuration().with_current_book().get(id=book_club_id)
    members_data = book_club.get_members_data()
    config = book_club_with_config.get_configuration()
    active_poll = BookClubPoll.objects.get_active_poll_for_book_club(book_club)
    current_book = book_club_with_config.current_book

    # Get most recent closed poll (last 24 hours)
    most_recent_closed_poll = (
        BookClubPoll.objects.filter(book_club=book_club)
        .recently_closed(hours=24)
        .with_options()
        .order_by("-poll_closes_at")
        .first()
    )

    # Get upcoming meetings
    upcoming_meetings = (
        Meeting.objects.filter(book_club=book_club)
        .upcoming()
        .select_related(
            "book",
            "in_charge_user",
        )
    )

    return TemplateResponse(
        request,
        "core/book_club_detail.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "members": members_data,
            "configuration": config,
            "active_poll": active_poll,
            "current_book": current_book,
            "most_recent_closed_poll": most_recent_closed_poll,
            "upcoming_meetings": upcoming_meetings,
        },
    )


@require_http_methods(["GET", "POST"])
@login_required
def book_club_create_view(request: HttpRequest) -> HttpResponse:
    """Render and handle the book club creation form.

    GET: Display the form
    POST: Create the book club, configuration, and make the user an admin member
    """
    if request.method == "POST":
        form = BookClubCreateForm(request.POST)

        if form.is_valid():
            book_club = BookClub.objects.create_with_admin(
                name=form.cleaned_data["name"],
                meeting_frequency_days=form.cleaned_data["meeting_frequency_days"],
                admin_user=request.user,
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


@require_GET
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def book_club_manage_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the book club management page.

    Displays forms to add members and manage admin privileges.
    Form submissions are handled by separate datastar endpoints.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    all_memberships = BookClubMembership.objects.for_book_club(book_club)

    return TemplateResponse(
        request,
        "core/book_club_manage.html",
        {
            "book_club": book_club,
            "memberships": all_memberships,
            "add_member_form": AddMemberForm(),
            "manage_member_form": ManageMemberForm(),
        },
    )


@require_POST
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def add_member_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Handle adding a member to the book club via datastar.

    Validates the form, adds the member, and returns an updated members list fragment.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    form = AddMemberForm(request.POST, book_club=book_club)

    if form.is_valid():
        user = form.cleaned_data["username"]
        book_club.add_member(user, is_admin=False)
        messages.success(request, f"{user.username} added to the book club!")

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships, "add_member_form": form}

    return TemplateResponse(request, "core/book_club_manage.html#members-list", context)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def grant_admin_view(request: HttpRequest, book_club_id: str, membership_id: str) -> TemplateResponse:
    """Handle granting admin privileges via datastar.

    Validates the form, grants admin, and returns an updated members list fragment.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    form = ManageMemberForm(request.POST)

    if form.is_valid():
        membership_id = form.cleaned_data["membership_id"]
        try:
            member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)
            if member.grant_admin():
                messages.success(request, f"{member.user.username} is now an admin!")
            else:
                messages.info(request, f"{member.user.username} is already an admin.")
        except BookClubMembership.DoesNotExist:
            messages.error(request, "Member not found.")

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships}

    return TemplateResponse(request, "core/book_club_manage.html#members-list", context)


@require_http_methods(["PATCH"])
@login_required
@permission_required("core.manage_book_club", (BookClub, "id", "book_club_id"))
def remove_admin_view(request: HttpRequest, book_club_id: str, membership_id: str) -> TemplateResponse:
    """Handle removing admin privileges via datastar.

    Validates the form, removes admin, and returns an updated members list fragment.
    """
    book_club = get_object_or_404(BookClub, id=book_club_id)
    username = str(request.user)
    membership = get_object_or_404(
        BookClubMembership,
        user__username=username,
        book_club=book_club,
    )
    requesting_user = membership.user

    form = ManageMemberForm(request.POST)

    if form.is_valid():
        membership_id = form.cleaned_data["membership_id"]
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

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships}

    return TemplateResponse(request, "core/book_club_manage.html#members-list", context)
