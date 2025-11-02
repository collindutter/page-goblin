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

from core.views.book_club import (
    book_club_create_view,
    book_club_detail_view,
    book_club_list_view,
    book_club_manage_view,
)
from core.views.home import index_view, profile_view

urlpatterns = [
    path("", index_view, name="index"),
    path("accounts/profile/", profile_view, name="account_profile"),
    path("book-clubs/", book_club_list_view, name="book_club_list"),
    path("book-clubs/create/", book_club_create_view, name="book_club_create"),
    path("book-clubs/<str:book_club_id>/", book_club_detail_view, name="book_club_detail"),
    path("book-clubs/<str:book_club_id>/manage/", book_club_manage_view, name="book_club_manage"),
]
