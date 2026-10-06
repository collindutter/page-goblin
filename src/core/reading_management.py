"""Reading-manager rules shared by transports, with side-effect-free club history."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.db.models import Case, OuterRef, Q, Subquery, Value, When

from core import models as domain

if TYPE_CHECKING:
    import uuid

    from core.reading_commands import ReadingCommand

PAGE_SIZE = 20
MAX_OFFSET = 10000


class ReadingManagementMixin:
    """Own-member mutations and explicitly scoped reading projections."""

    @staticmethod
    def _require_reading_member(club: domain.BookClub, actor: domain.User) -> None:
        if not domain.User.objects.filter(pk=actor.pk, is_active=True, is_demo=False).exists() or not club.is_member(
            actor
        ):
            raise PermissionDenied

    def inspect_for_agent(
        self, club: domain.BookClub, actor: domain.User, *, book_id: uuid.UUID | None = None, offset: int = 0
    ) -> dict[str, object]:
        """Read current/previous/closed history without lazy closure or foreign-club data."""
        self._require_reading_member(club, actor)
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= MAX_OFFSET:
            msg = "Offset must be between 0 and 10000."
            raise ValidationError(msg)
        history = domain.BookClubCurrentBookHistory.objects.filter(book_club=club, book_id=OuterRef("pk")).order_by(
            "-set_at", "-pk"
        )
        association = Q(pk=club.current_book_id) | Q(book_club_history__book_club=club)
        if book_id is not None:
            association |= Q(meetings__book_club=club)
        books = (
            domain.Book.objects.filter(association)
            .distinct()
            .annotate(
                reading_history_id=Subquery(history.values("pk")[:1]),
                reading_set_at=Subquery(history.values("set_at")[:1]),
                reading_closed_at=Subquery(history.values("closed_at")[:1]),
                is_current=Case(When(pk=club.current_book_id, then=Value(1)), default=Value(0)),
            )
            .order_by("-is_current", models.F("reading_set_at").desc(nulls_last=True), "pk")
        )
        if book_id is not None:
            books = books.filter(pk=book_id)
            if not books.exists():
                msg = "Book not found in your club's reading history or meetings."
                raise ValidationError(msg)
        page = list(books[offset : offset + PAGE_SIZE + 1])
        return {
            "book_club_id": str(club.pk),
            "offset": offset,
            "next_offset": offset + PAGE_SIZE if len(page) > PAGE_SIZE and offset + PAGE_SIZE <= MAX_OFFSET else None,
            "books": [self._reading_projection(club, actor, book) for book in page[:PAGE_SIZE]],
        }

    @staticmethod
    def _own_status(rating: domain.BookClubRating | None) -> dict[str, object] | None:
        if rating is None:
            return None
        return {
            "rating": rating.rating,
            "rating_scale": rating.rating_scale,
            "progress": rating.reading_progress,
        }

    def _reading_projection(self, club: domain.BookClub, actor: domain.User, book: domain.Book) -> dict[str, object]:
        ratings = list(domain.BookClubRating.objects.filter(book_club=club, book=book).select_related("rated_by_user"))
        own = next((rating for rating in ratings if rating.rated_by_user_id == actor.pk), None)
        config = club.get_configuration()
        scale = config.rating_scale_type if config else domain.BookClubConfiguration.RatingScaleType.FIVE_STAR
        projection: dict[str, object] = {
            "book_id": str(book.pk),
            "title": book.title,
            "author": book.author,
            "url": book.url,
            "source": "club_reading_history"
            if book.reading_history_id
            else ("club_current_book" if club.current_book_id == book.pk else "club_meeting"),
            "history_entry_id": str(book.reading_history_id) if book.reading_history_id else None,
            "is_current": club.current_book_id == book.pk,
            "set_at": book.reading_set_at.isoformat() if book.reading_set_at else None,
            "closed_at": book.reading_closed_at.isoformat() if book.reading_closed_at else None,
            "can_rate": club.can_rate_book(book),
            "can_update_progress": club.current_book_id == book.pk,
            "rating_scale": scale,
            "own_status": self._own_status(own),
            "ratings_visible": club.are_ratings_visible_to_user(book, actor),
        }
        if projection["ratings_visible"]:
            values = [value for rating in ratings if (value := rating.normalize_rating(scale)) is not None]
            projection["ratings"] = [
                {"member_id": rating.rated_by_user_id, "rating": rating.rating, "rating_scale": rating.rating_scale}
                for rating in ratings
                if rating.rating is not None
            ]
            projection["rating_count"] = len(values)
            projection["average_rating"] = sum(values) / len(values) if values else None
        return projection

    @transaction.atomic
    def execute_agent_change(
        self, book_club: domain.BookClub, actor: domain.User, command: ReadingCommand
    ) -> dict[str, object]:
        """Validate the club's scale and eligibility, then update only the caller's record."""
        club = domain.BookClub.objects.select_for_update().get(pk=book_club.pk)
        self._require_reading_member(club, actor)
        book = domain.Book.objects.filter(pk=command.book_id).first()
        if book is None or not club.can_rate_book(book):
            msg = "This book is not open for ratings in your club."
            raise ValidationError(msg)
        forms = import_module("core.forms")  # forms imports models during startup
        if command.operation == "rate":
            config = club.get_configuration()
            scale = config.rating_scale_type if config else domain.BookClubConfiguration.RatingScaleType.FIVE_STAR
            form = forms.get_rating_form_class(scale)({"rating": command.rating})
            if not form.is_valid():
                raise ValidationError(form.errors.as_text())
            rating, _created, changed = domain.BookClubRating.objects.create_or_update_rating(
                book=book,
                book_club=club,
                user=actor,
                rating_value=float(form.cleaned_data["rating"]),
                rating_scale=scale,
            )
        else:
            if club.current_book_id != book.pk:
                msg = "Progress can only be updated for the current book."
                raise ValidationError(msg)
            form = forms.CurrentBookProgressForm({"progress": command.progress})
            if not form.is_valid():
                raise ValidationError(form.errors.as_text())
            rating, _created, changed = domain.BookClubRating.objects.create_or_update_progress(
                book=book, book_club=club, user=actor, progress_value=form.cleaned_data["progress"]
            )
        return {
            "book_id": str(book.pk),
            "operation": command.operation,
            "own_status": self._own_status(rating),
            "changed": changed,
            "summary": "Own reading status saved.",
        }
