"""Book club views and management."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET, require_http_methods

from core.decorators import require_book_club_admin, require_book_club_member
from core.forms import AddMemberForm, BookClubCreateForm, ManageMemberForm
from core.models import BookClub, BookClubMembership, User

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
@require_book_club_member
def book_club_detail_view(request: HttpRequest, book_club_id: str) -> TemplateResponse:
    """Render the book club detail page.

    Shows configuration, members, and admin information for a specific book club.
    Only accessible to members of the book club.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    membership = request.membership  # type: ignore[attr-defined]

    book_club_with_config = BookClub.objects.with_configuration().get(id=book_club_id)
    members_data = book_club.get_members_data()
    config = book_club_with_config.get_configuration()

    return TemplateResponse(
        request,
        "core/book_club_detail.html",
        {
            "book_club": book_club,
            "is_admin": membership.is_admin,
            "members": members_data,
            "configuration": config,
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
            user, _ = User.objects.get_or_create_from_request(request)

            book_club = BookClub.objects.create_with_admin(
                name=form.cleaned_data["name"],
                meeting_frequency_days=form.cleaned_data["meeting_frequency_days"],
                admin_user=user,
            )

            messages.success(request, f"Book club '{book_club.name}' created successfully!")
            return redirect("book_club_detail", book_club_id=book_club.id)

        return TemplateResponse(
            request,
            "core/book_club_create.html",
            {
                "errors": form.errors,
                "name": request.POST.get("name", ""),
                "meeting_frequency_days": request.POST.get("meeting_frequency_days", ""),
            },
        )

    return TemplateResponse(
        request,
        "core/book_club_create.html",
        {},
    )


def _process_add_member(request: HttpRequest, book_club: BookClub, form: AddMemberForm | ManageMemberForm) -> None:
    """Process adding a member to the book club."""
    user = form.cleaned_data["username"]
    try:
        book_club.add_member(user, is_admin=False)
        messages.success(request, f"{user.username} added to the book club!")
    except ValueError as e:
        messages.warning(request, str(e))


def _process_membership_action(
    request: HttpRequest,
    book_club: BookClub,
    form: ManageMemberForm | AddMemberForm,
    action: str,
    requesting_user: User,
) -> None:
    """Process grant or remove admin action on a membership."""
    membership_id = form.cleaned_data["membership_id"]
    try:
        member = BookClubMembership.objects.get(id=membership_id, book_club=book_club)

        if action == "grant_admin":
            if member.grant_admin():
                messages.success(request, f"{member.user.username} is now an admin!")
            else:
                messages.info(request, f"{member.user.username} is already an admin.")
        else:  # remove_admin
            try:
                if member.remove_admin(requesting_user):
                    messages.success(request, f"{member.user.username} is no longer an admin.")
                else:
                    messages.info(request, f"{member.user.username} is not an admin.")
            except PermissionError as e:
                messages.error(request, str(e))

    except BookClubMembership.DoesNotExist:
        messages.error(request, "Member not found.")


@require_http_methods(["GET", "POST"])
@login_required
@require_book_club_admin
def book_club_manage_view(request: HttpRequest, book_club_id: str) -> HttpResponse:
    """Render and handle the book club management page.

    Allows admins to:
    - Add members by username
    - Grant admin privileges to existing members
    - Remove admin privileges from existing members
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    membership = request.membership  # type: ignore[attr-defined]
    requesting_user = membership.user

    if request.method == "POST":
        action = request.POST.get("action")

        # Route to correct form based on action
        if action == "add_member":
            form = AddMemberForm(request.POST)
        elif action in ("grant_admin", "remove_admin"):
            form = ManageMemberForm(request.POST)
        else:
            return redirect("book_club_manage", book_club_id=book_club_id)

        # Validate form early - single validation point
        if not form.is_valid():
            for errors in form.errors.values():
                for error in errors:
                    messages.error(request, str(error))
            return redirect("book_club_manage", book_club_id=book_club_id)

        # Handle valid actions
        if action == "add_member":
            _process_add_member(request, book_club, form)
        elif action in ("grant_admin", "remove_admin"):
            _process_membership_action(request, book_club, form, action, requesting_user)

        return redirect("book_club_manage", book_club_id=book_club_id)

    # GET request
    all_memberships = BookClubMembership.objects.for_book_club(book_club)

    return TemplateResponse(
        request,
        "core/book_club_manage.html",
        {
            "book_club": book_club,
            "memberships": all_memberships,
        },
    )
