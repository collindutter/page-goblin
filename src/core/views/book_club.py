"""Book club views and management."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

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


@require_GET
@login_required
@require_book_club_admin
def book_club_manage_view(request: HttpRequest, _book_club_id: str) -> TemplateResponse:
    """Render the book club management page.

    Displays forms to add members and manage admin privileges.
    Form submissions are handled by separate datastar endpoints.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    all_memberships = BookClubMembership.objects.for_book_club(book_club)

    return TemplateResponse(
        request,
        "core/book_club_manage.html",
        {
            "book_club": book_club,
            "memberships": all_memberships,
        },
    )


@require_POST
@login_required
@require_book_club_admin
def add_member_view(request: HttpRequest, _book_club_id: str) -> TemplateResponse:
    """Handle adding a member to the book club via datastar.

    Validates the form, adds the member, and returns an updated members list fragment.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    form = AddMemberForm(request.POST)

    if form.is_valid():
        user = form.cleaned_data["username"]
        try:
            book_club.add_member(user, is_admin=False)
            messages.success(request, f"{user.username} added to the book club!")
        except ValueError as e:
            messages.warning(request, str(e))
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships}

    return TemplateResponse(request, "core/book_club_manage.html#members-list", context)


@require_http_methods(["PATCH"])
@login_required
@require_book_club_admin  # type: ignore[arg-type]
def grant_admin_view(request: HttpRequest, _book_club_id: str, membership_id: str) -> TemplateResponse:
    """Handle granting admin privileges via datastar.

    Validates the form, grants admin, and returns an updated members list fragment.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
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
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships}

    return TemplateResponse(request, "core/book_club_manage.html#members-list", context)


@require_http_methods(["PATCH"])
@login_required
@require_book_club_admin  # type: ignore[arg-type]
def remove_admin_view(request: HttpRequest, _book_club_id: str, membership_id: str) -> TemplateResponse:
    """Handle removing admin privileges via datastar.

    Validates the form, removes admin, and returns an updated members list fragment.
    """
    book_club = request.book_club  # type: ignore[attr-defined]
    membership = request.membership  # type: ignore[attr-defined]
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
    else:
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, str(error))

    # Render members-list partial
    all_memberships = BookClubMembership.objects.for_book_club(book_club)
    context = {"book_club": book_club, "memberships": all_memberships}

    return TemplateResponse(request, "core/book_club_manage.html#members-list", context)
