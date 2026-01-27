"""Main NinjaAPI instance and configuration."""

from django.http import Http404, HttpRequest, HttpResponse
from ninja import NinjaAPI
from ninja.errors import ValidationError as NinjaValidationError

from api.auth import JWTAuth
from api.routers.auth import router as auth_router
from api.routers.book_clubs import router as book_clubs_router
from api.routers.polls import router as polls_router
from api.routers.users import router as users_router

api = NinjaAPI(
    title="Page Goblin API",
    version="1.0.0",
    description="REST API for Page Goblin Book Club Management",
    auth=JWTAuth(),
    urls_namespace="api",
)

# Register routers
api.add_router("/auth", auth_router)
api.add_router("/users", users_router)
api.add_router("/book-clubs", book_clubs_router)
api.add_router("/book-clubs", polls_router)


@api.exception_handler(Http404)
def handle_404(request: HttpRequest, _exc: Http404) -> HttpResponse:
    """Handle 404 errors."""
    return api.create_response(request, {"detail": "Not found"}, status=404)


@api.exception_handler(NinjaValidationError)
def handle_validation_error(request: HttpRequest, exc: NinjaValidationError) -> HttpResponse:
    """Handle validation errors."""
    return api.create_response(request, {"detail": exc.errors}, status=422)


@api.exception_handler(PermissionError)
def handle_permission_error(request: HttpRequest, exc: PermissionError) -> HttpResponse:
    """Handle permission errors."""
    return api.create_response(request, {"detail": str(exc) or "Permission denied"}, status=403)
