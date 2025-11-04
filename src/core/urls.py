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
    add_member_view,
    book_club_create_view,
    book_club_detail_view,
    book_club_list_view,
    book_club_manage_view,
    grant_admin_view,
    remove_admin_view,
)
from core.views.home import index_view, profile_view, set_timezone_view
from core.views.polls import (
    add_poll_option_view,
    poll_change_vote_view,
    poll_create_view,
    poll_detail_view,
    poll_manage_view,
    poll_vote_view,
)

urlpatterns = [
    path("", index_view, name="index"),
    path("set-timezone/", set_timezone_view, name="set_timezone"),
    path("accounts/profile/", profile_view, name="account_profile"),
    path("book-clubs/", book_club_list_view, name="book_club_list"),
    path("book-clubs/create/", book_club_create_view, name="book_club_create"),
    path("book-clubs/<str:book_club_id>/", book_club_detail_view, name="book_club_detail"),
    path("book-clubs/<str:book_club_id>/manage/", book_club_manage_view, name="book_club_manage"),
    path("book-clubs/<str:book_club_id>/members/", add_member_view, name="add_member"),
    path("book-clubs/<str:book_club_id>/polls/create/", poll_create_view, name="poll_create"),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/", poll_detail_view, name="poll_detail"),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/manage/", poll_manage_view, name="poll_manage"),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/options/", add_poll_option_view, name="add_poll_option"),
    path("book-clubs/<str:book_club_id>/polls/<str:poll_id>/vote/", poll_vote_view, name="poll_vote"),
    path(
        "book-clubs/<str:book_club_id>/polls/<str:poll_id>/change-vote/",
        poll_change_vote_view,
        name="poll_change_vote",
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
]
