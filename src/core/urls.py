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

from core.views.api import book_search_view
from core.views.book_clubs import (
    activity_list_view,
    book_add_view,
    book_club_books_list_view,
    book_club_config_view,
    book_club_create_view,
    book_club_detail_view,
    book_club_members_view,
    book_club_stats_view,
    book_club_wrapped_banner_dismiss_view,
    book_club_wrapped_redirect_view,
    book_club_wrapped_share_view,
    book_club_wrapped_shares_view,
    book_club_wrapped_view,
    book_detail_view,
    book_note_view,
    book_recommendation_view,
    book_recommendations_view,
    current_book_progress_view,
    delete_book_club_view,
    demote_to_member_view,
    grant_admin_view,
    join_book_club_link_view,
    join_book_club_view,
    leave_book_club_view,
    make_manager_view,
    rate_book_view,
    remove_admin_view,
    remove_member_view,
    rotation_membership_update_view,
    rotation_remove_member_view,
    rotation_reset_view,
    update_member_status_view,
)
from core.views.comparisons import (
    cancel_comparison_session_view,
    comparison_view,
    ranking_entry_view,
    start_comparison_session_view,
    user_ranking_view,
)
from core.views.connected_mcp_clients import connected_mcp_clients_view, revoke_mcp_client_view
from core.views.global_comparisons import (
    cancel_global_comparison_session_view,
    global_comparison_view,
    global_ranking_entry_view,
    global_user_ranking_view,
    start_global_comparison_session_view,
)
from core.views.home import (
    dashboard_manage_view,
    dashboard_reset_order_view,
    feedback_view,
    global_activity_list_view,
    index_view,
    notification_settings_view,
    pet_goblin_view,
    profile_view,
    public_profile_view,
    rating_scale_settings_view,
    user_ratings_view,
    wrapped_home_banner_dismiss_view,
)
from core.views.meetings import (
    meeting_create_view,
    meeting_detail_view,
    meeting_edit_view,
    meeting_ics_download_view,
    meeting_list_view,
    meeting_place_rating_view,
    meeting_proposal_availability_update_view,
    meeting_proposal_create_view,
    meeting_proposal_detail_view,
    meeting_proposal_finalize_view,
    meeting_proposal_list_view,
    meeting_proposal_manage_view,
    meeting_proposal_updates_stream,
    meeting_rsvp_view,
)
from core.views.polls import (
    add_poll_option_view,
    delete_poll_option_view,
    edit_poll_option_view,
    poll_cancel_view,
    poll_close_early_view,
    poll_create_view,
    poll_detail_view,
    poll_draw_toggle_view,
    poll_finalize_view,
    poll_list_view,
    poll_manage_view,
    poll_open_early_view,
    poll_select_suggesters_view,
    poll_suggester_toggle_view,
    poll_toggle_selection_mode_view,
    poll_update_closing_time_view,
    poll_vote_edit_view,
    poll_vote_view,
)
from core.views.whats_new import whats_new_view

urlpatterns = [
    path("", index_view, name="index"),
    # API endpoints
    path("api/books/search/", book_search_view, name="book_search"),
    path("dashboard/manage/", dashboard_manage_view, name="dashboard_manage"),
    path("dashboard/reset-order/", dashboard_reset_order_view, name="dashboard_reset_order"),
    path("accounts/profile/", profile_view, name="account_profile"),
    path("accounts/notifications/", notification_settings_view, name="account_notifications"),
    path("accounts/rating-scale/", rating_scale_settings_view, name="account_rating_scale"),
    path("accounts/mcp-clients/", connected_mcp_clients_view, name="account_mcp_clients"),
    path("accounts/mcp-clients/<str:client_id>/", revoke_mcp_client_view, name="account_revoke_mcp_client"),
    path("my-ratings/", user_ratings_view, name="user_ratings"),
    path("pet-goblin/", pet_goblin_view, name="pet_goblin"),
    path("activities/", global_activity_list_view, name="global_activity_list"),
    path("u/<str:username>/", public_profile_view, name="public_profile"),
    path("feedback/", feedback_view, name="feedback"),
    path("whats-new/", whats_new_view, name="whats_new"),
    path("book-clubs/create/", book_club_create_view, name="book_club_create"),
    path("book-clubs/join/", join_book_club_view, name="book_club_join"),
    path("book-clubs/join/<str:shortcode>/", join_book_club_link_view, name="book_club_join_link"),
    path("book-clubs/<uuid:book_club_id>/", book_club_detail_view, name="book_club_detail"),
    path("book-clubs/<uuid:book_club_id>/stats/", book_club_stats_view, name="book_club_stats"),
    path("book-clubs/<uuid:book_club_id>/wrapped/", book_club_wrapped_redirect_view, name="book_club_wrapped_current"),
    path("book-clubs/<uuid:book_club_id>/wrapped/<int:year>/", book_club_wrapped_view, name="book_club_wrapped"),
    path(
        "book-clubs/<uuid:book_club_id>/wrapped/<int:year>/share/<slug:kind>.png",
        book_club_wrapped_share_view,
        name="book_club_wrapped_share",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/wrapped/<int:year>/hide-banner/",
        book_club_wrapped_banner_dismiss_view,
        name="book_club_wrapped_banner_dismiss",
    ),
    path("wrapped/<int:year>/hide-banner/", wrapped_home_banner_dismiss_view, name="wrapped_home_banner_dismiss"),
    path(
        "book-clubs/<uuid:book_club_id>/wrapped/<int:year>/shares/",
        book_club_wrapped_shares_view,
        name="book_club_wrapped_shares",
    ),
    path("book-clubs/<uuid:book_club_id>/activities/", activity_list_view, name="activity_list"),
    path("book-clubs/<uuid:book_club_id>/members/", book_club_members_view, name="book_club_members"),
    path("book-clubs/<uuid:book_club_id>/books/", book_club_books_list_view, name="book_club_books_list"),
    path("book-clubs/<uuid:book_club_id>/books/add/", book_add_view, name="book_add"),
    path("book-clubs/<uuid:book_club_id>/books/<uuid:book_id>/", book_detail_view, name="book_detail"),
    path("book-clubs/<uuid:book_club_id>/books/<uuid:book_id>/notes/", book_note_view, name="book_note"),
    path(
        "book-clubs/<uuid:book_club_id>/books/<uuid:book_id>/recommendations/",
        book_recommendations_view,
        name="book_recommendations",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/books/<uuid:book_id>/recommendations/<uuid:recommendation_id>/",
        book_recommendation_view,
        name="book_recommendation",
    ),
    path("book-clubs/<uuid:book_club_id>/config/", book_club_config_view, name="book_club_config"),
    path("book-clubs/<uuid:book_club_id>/delete/", delete_book_club_view, name="delete_book_club"),
    path(
        "book-clubs/<uuid:book_club_id>/current-book-progress/",
        current_book_progress_view,
        name="current_book_progress",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/books/<uuid:book_id>/rate/",
        rate_book_view,
        name="rate_book",
    ),
    # Rotation management URLs
    path(
        "book-clubs/<uuid:book_club_id>/rotation/reset/",
        rotation_reset_view,
        name="rotation_reset",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/rotation/remove/<uuid:membership_id>/",
        rotation_remove_member_view,
        name="rotation_remove_member",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/rotation/memberships/<uuid:membership_id>/",
        rotation_membership_update_view,
        name="rotation_membership_update",
    ),
    path("book-clubs/<uuid:book_club_id>/polls/", poll_list_view, name="poll_list"),
    path("book-clubs/<uuid:book_club_id>/polls/create/", poll_create_view, name="poll_create"),
    path("book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/", poll_detail_view, name="poll_detail"),
    path("book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/manage/", poll_manage_view, name="poll_manage"),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/select-suggesters/",
        poll_select_suggesters_view,
        name="poll_select_suggesters",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/selection-mode/",
        poll_toggle_selection_mode_view,
        name="poll_toggle_selection_mode",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/suggesters/<str:user_id>/",
        poll_suggester_toggle_view,
        name="poll_suggester_toggle",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/draw/<str:user_id>/",
        poll_draw_toggle_view,
        name="poll_draw_toggle",
    ),
    path("book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/options/", add_poll_option_view, name="add_poll_option"),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/options/<uuid:option_id>/edit/",
        edit_poll_option_view,
        name="edit_poll_option",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/options/<uuid:option_id>/delete/",
        delete_poll_option_view,
        name="delete_poll_option",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/update-closing-time/",
        poll_update_closing_time_view,
        name="poll_update_closing_time",
    ),
    path("book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/vote/", poll_vote_view, name="poll_vote"),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/vote/edit/",
        poll_vote_edit_view,
        name="poll_vote_edit",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/finalize/",
        poll_finalize_view,
        name="poll_finalize",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/cancel/",
        poll_cancel_view,
        name="poll_cancel",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/close-early/",
        poll_close_early_view,
        name="poll_close_early",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/polls/<uuid:poll_id>/open-early/",
        poll_open_early_view,
        name="poll_open_early",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/memberships/<uuid:membership_id>/grant-admin/",
        grant_admin_view,
        name="grant_admin",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/memberships/<uuid:membership_id>/remove-admin/",
        remove_admin_view,
        name="remove_admin",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/memberships/<uuid:membership_id>/make-manager/",
        make_manager_view,
        name="make_manager",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/memberships/<uuid:membership_id>/demote-to-member/",
        demote_to_member_view,
        name="demote_to_member",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/memberships/<uuid:membership_id>/status/",
        update_member_status_view,
        name="update_member_status",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/memberships/<uuid:membership_id>/remove/",
        remove_member_view,
        name="remove_member",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/leave/",
        leave_book_club_view,
        name="leave_book_club",
    ),
    # Meetings
    path(
        "book-clubs/<uuid:book_club_id>/meetings/",
        meeting_list_view,
        name="meeting_list",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/create/",
        meeting_create_view,
        name="meeting_create",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/<uuid:meeting_id>/",
        meeting_detail_view,
        name="meeting_detail",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/<uuid:meeting_id>/edit/",
        meeting_edit_view,
        name="meeting_edit",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/<uuid:meeting_id>/place-rating/",
        meeting_place_rating_view,
        name="meeting_place_rating",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/<uuid:meeting_id>/rsvp/",
        meeting_rsvp_view,
        name="meeting_rsvp",
    ),
    # Meeting proposals
    path(
        "book-clubs/<uuid:book_club_id>/proposals/",
        meeting_proposal_list_view,
        name="meeting_proposal_list",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/proposals/create/",
        meeting_proposal_create_view,
        name="meeting_proposal_create",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/proposals/<uuid:proposal_id>/",
        meeting_proposal_detail_view,
        name="meeting_proposal_detail",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/proposals/<uuid:proposal_id>/manage/",
        meeting_proposal_manage_view,
        name="meeting_proposal_manage",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/proposals/<uuid:proposal_id>/availability/",
        meeting_proposal_availability_update_view,
        name="meeting_proposal_availability_update",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/proposals/<uuid:proposal_id>/updates/",
        meeting_proposal_updates_stream,
        name="meeting_proposal_updates",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/meetings/proposals/<uuid:proposal_id>/finalize/",
        meeting_proposal_finalize_view,
        name="meeting_proposal_finalize",
    ),
    # Meeting ICS download
    path(
        "book-clubs/<uuid:book_club_id>/meetings/<uuid:meeting_id>/ics/",
        meeting_ics_download_view,
        name="meeting_ics_download",
    ),
    # Pairwise comparison ranking
    path(
        "book-clubs/<uuid:book_club_id>/compare/",
        comparison_view,
        name="comparison",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/compare/start/<uuid:book_id>/",
        start_comparison_session_view,
        name="start_comparison",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/compare/cancel/",
        cancel_comparison_session_view,
        name="cancel_comparison",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/my-ranking/",
        user_ranking_view,
        name="user_ranking",
    ),
    path(
        "book-clubs/<uuid:book_club_id>/my-ranking/<uuid:book_id>/",
        ranking_entry_view,
        name="ranking_entry",
    ),
    # Global ranking (cross-club personal rankings)
    path(
        "global-ranking/",
        global_comparison_view,
        name="global_comparison",
    ),
    path(
        "global-ranking/start/<uuid:book_id>/",
        start_global_comparison_session_view,
        name="start_global_comparison",
    ),
    path(
        "global-ranking/cancel/",
        cancel_global_comparison_session_view,
        name="cancel_global_comparison",
    ),
    path(
        "global-ranking/ranking/",
        global_user_ranking_view,
        name="global_user_ranking",
    ),
    path(
        "global-ranking/<uuid:book_id>/",
        global_ranking_entry_view,
        name="global_ranking_entry",
    ),
]
