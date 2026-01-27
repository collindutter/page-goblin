"""API URL configuration."""

from django.urls import URLPattern, URLResolver, path
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from api.views import BookClubDetailView, BookClubListView, CurrentUserView, RegisterView

urlpatterns: list[URLPattern | URLResolver] = [
    # Auth - JWT token endpoints
    path("auth/login/", TokenObtainPairView.as_view(), name="api_token_obtain"),
    path("auth/register/", RegisterView.as_view(), name="api_register"),
    path("auth/token/refresh/", TokenRefreshView.as_view(), name="api_token_refresh"),
    path("auth/user/", CurrentUserView.as_view(), name="api_current_user"),
    # Book Clubs
    path("book-clubs/", BookClubListView.as_view(), name="api_book_club_list"),
    path("book-clubs/<uuid:pk>/", BookClubDetailView.as_view(), name="api_book_club_detail"),
]
