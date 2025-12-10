"""URL configuration for giface project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/

Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))

"""

from django.urls import path

from core.views.book_clubs import (
    activity_list_view,
    book_add_view,
    book_club_books_list_view,
    book_club_config_view,
    book_club_create_view,
    book_club_detail_view,
    book_club_list_view,
    book_club_members_view,
    book_detail_view,
    grant_admin_view,
    join_book_club_link_view,
    join_book_club_view,
    leave_book_club_view,
    mark_did_not_read_view,
    rate_book_view,
    remove_admin_view,
    remove_member_view,
    rotation_membership_update_view,
    rotation_remove_member_view,
    rotation_reset_view,
    update_current_book_status_view,
    update_member_status_view,
)
from core.views.home import index_view, profile_view, user_ratings_view
from core.views.meetings import (
    meeting_create_view,
    meeting_ics_download_view,
    meeting_list_view,
    meeting_proposal_availability_update_view,
    meeting_proposal_create_view,
    meeting_proposal_detail_view,
    meeting_proposal_finalize_view,
    meeting_proposal_list_view,
    meeting_proposal_updates_stream,
)
from core.views.polls import (
    add_poll_option_view,
    delete_poll_option_view,
    edit_poll_option_view,
    poll_cancel_view,
    poll_close_early_view,
    poll_create_view,
    poll_detail_view,
    poll_finalize_view,
    poll_list_view,
    poll_manage_view,
    poll_select_suggestors_view,
    poll_suggestor_toggle_view,
    poll_toggle_selection_mode_view,
    poll_update_closing_time_view,
    poll_vote_edit_view,
    poll_vote_view,
)

urlpatterns = [
    path("", index_view, name="index"),
    path("accounts/profile/", profile_view, name="account_profile"),
    path("my-ratings/", user_ratings_view, name="user_ratings"),
    path("book-clubs/", book_club_list_view, name="book_club_list"),
    path("book-clubs/create/", book_club_create_view, name="book_club_create"),
    path("book-clubs/join/", join_book_club_view, name="book_club_join"),
    path("book-clubs/join/<str:shortcode>/", join_book_club_link_view, name="book_club_join_link"),
    path("book-clubs/<str:book_club_id>/", book_club_detail_view, name="book_club_detail"),
    path("book-clubs/<str:book_club_id>/activities/", activity_list_view, name="activity_list"),
    path("book-clubs/<str:book_club_id>/members/", book_club_members_view, name="book_club_members"),
    path("book-clubs/<str:book_club_id>/books/", book_club_books_list_view, name="book_club_books_list"),
    path("book-clubs/<str:book_club_id>/books/add/", book_add_view, name="book_add"),
    path("book-clubs/<str:book_club_id>/books/<str:book_id>/", book_detail_view, name="book_detail"),
    path("book-clubs/<str:book_club_id>/config/", book_club_config_view, name="book_club_config"),
    path(
        "book-clubs/<str:book_club_id>/current-book-rating/",
        update_current_book_status_view,
        name="current_book_rating",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/<str:meeting_id>/rate/",
        rate_book_view,
        name="rate_book",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/<str:meeting_id>/did-not-read/",
        mark_did_not_read_view,
        name="mark_did_not_read",
    ),
    # Rotation management URLs
    path(
        "book-clubs/<str:book_club_id>/rotation/reset/",
        rotation_reset_view,
        name="rotation_reset",
    ),
    path(
        "book-clubs/<str:book_club_id>/rotation/remove/<str:membership_id>/",
        rotation_remove_member_view,
        name="rotation_remove_member",
    ),
    path(
        "book-clubs/<str:book_club_id>/rotation/memberships/<str:membership_id>/",
        rotation_membership_update_view,
        name="rotation_membership_update",
    ),
    path("book-clubs/<str:book_club_id>/polls/", poll_list_view, name="poll_list"),
    path("book-clubs/<str:book_club_id>/polls/create/", poll_create_view, name="poll_create"),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/", poll_detail_view, name="poll_detail"),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/manage/", poll_manage_view, name="poll_manage"),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/select-suggestors/",
        poll_select_suggestors_view,
        name="poll_select_suggestors",
    ),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/selection-mode/",
        poll_toggle_selection_mode_view,
        name="poll_toggle_selection_mode",
    ),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/suggestors/<str:user_id>/",
        poll_suggestor_toggle_view,
        name="poll_suggestor_toggle",
    ),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/options/", add_poll_option_view, name="add_poll_option"),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/options/<str:option_id>/edit/",
        edit_poll_option_view,
        name="edit_poll_option",
    ),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/options/<str:option_id>/delete/",
        delete_poll_option_view,
        name="delete_poll_option",
    ),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/update-closing-time/",
        poll_update_closing_time_view,
        name="poll_update_closing_time",
    ),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/vote/", poll_vote_view, name="poll_vote"),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/vote/edit/",
        poll_vote_edit_view,
        name="poll_vote_edit",
    ),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/finalize/",
        poll_finalize_view,
        name="poll_finalize",
    ),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/cancel/",
        poll_cancel_view,
        name="poll_cancel",
    ),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/close-early/",
        poll_close_early_view,
        name="poll_close_early",
    ),
    path(
        "book-clubs/<str:book_club_id>/memberships/<str:membership_id>/grant-admin/",
        grant_admin_view,
        name="grant_admin",
    ),
    path(
        "book-clubs/<str:book_club_id>/memberships/<str:membership_id>/remove-admin/",
        remove_admin_view,
        name="remove_admin",
    ),
    path(
        "book-clubs/<str:book_club_id>/memberships/<str:membership_id>/status/",
        update_member_status_view,
        name="update_member_status",
    ),
    path(
        "book-clubs/<str:book_club_id>/memberships/<str:membership_id>/remove/",
        remove_member_view,
        name="remove_member",
    ),
    path(
        "book-clubs/<str:book_club_id>/leave/",
        leave_book_club_view,
        name="leave_book_club",
    ),
    # Meetings
    path(
        "book-clubs/<str:book_club_id>/meetings/",
        meeting_list_view,
        name="meeting_list",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/create/",
        meeting_create_view,
        name="meeting_create",
    ),
    # Meeting proposals
    path(
        "book-clubs/<str:book_club_id>/proposals/",
        meeting_proposal_list_view,
        name="meeting_proposal_list",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/proposals/create/",
        meeting_proposal_create_view,
        name="meeting_proposal_create",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/proposals/<str:proposal_id>/",
        meeting_proposal_detail_view,
        name="meeting_proposal_detail",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/proposals/<str:proposal_id>/availability/",
        meeting_proposal_availability_update_view,
        name="meeting_proposal_availability_update",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/proposals/<str:proposal_id>/updates/",
        meeting_proposal_updates_stream,
        name="meeting_proposal_updates",
    ),
    path(
        "book-clubs/<str:book_club_id>/meetings/proposals/<str:proposal_id>/finalize/",
        meeting_proposal_finalize_view,
        name="meeting_proposal_finalize",
    ),
    # Meeting ICS download
    path(
        "book-clubs/<str:book_club_id>/meetings/<str:meeting_id>/ics/",
        meeting_ics_download_view,
        name="meeting_ics_download",
    ),
]
