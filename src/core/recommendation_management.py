"""Book recommendation rules for direct agent changes and side-effect-free inspection."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q

from core import models as domain

if TYPE_CHECKING:
    from types import ModuleType
    from uuid import UUID

    from core.recommendation_commands import RecommendationCommand

_PAGE_SIZE = 20
_MAX_OFFSET = 10000


class RecommendationManagementMixin:
    """Manager operations; callers supply identity, and the recommender is always the actor."""

    def _forms(self) -> ModuleType:
        # forms imports models, so resolve it only after model class construction.
        return import_module("core.forms")

    @staticmethod
    def _require_member(book_club: domain.BookClub, actor: domain.User) -> None:
        if not book_club.is_member(actor):
            raise PermissionDenied

    @staticmethod
    def _club_read(book_club: domain.BookClub, book_id: UUID) -> domain.Book:
        book = domain.Book.objects.filter(pk=book_id).first()
        if book is None or not book_club.can_recommend_from(book):
            message = "That book isn't one this club has read."
            raise ValidationError(message)
        return book

    @staticmethod
    def _detail(recommendation: domain.BookRecommendation) -> dict[str, object]:
        book = recommendation.recommended_book
        return {
            "recommendation_id": str(recommendation.pk),
            "for_book_id": str(recommendation.source_book_id),
            "for_book_title": recommendation.source_book.title,
            "title": book.title,
            "author": book.author,
            "url": book.url,
            "reason": recommendation.reason,
            "recommended_by_user_id": recommendation.recommended_by_user_id,
            "recommended_by": recommendation.recommended_by_user.username,
            "created_at": recommendation.created_at.isoformat(),
        }

    def inspect_for_agent(
        self,
        book_club: domain.BookClub,
        actor: domain.User,
        book_id: UUID | None = None,
        offset: int = 0,
    ) -> dict[str, object]:
        """Read the club's reads that take recommendations, and recommendations newest first (20 per page)."""
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= _MAX_OFFSET:
            message = "Offset must be an integer from 0 to 10000."
            raise ValidationError(message)
        self._require_member(book_club, actor)
        recommendations = domain.BookRecommendation.objects.filter(book_club=book_club).select_related(
            "recommended_book", "source_book", "recommended_by_user"
        )
        if book_id is not None:
            recommendations = recommendations.filter(source_book=self._club_read(book_club, book_id))
        reads = (
            domain.Book.objects.filter(book_club_history__book_club=book_club)
            .distinct()
            .annotate(
                recommendation_count=Count(
                    "recommendations_from", filter=Q(recommendations_from__book_club=book_club), distinct=True
                )
            )
            .order_by("title", "pk")
        )
        page = list(recommendations.order_by("-created_at", "pk")[offset : offset + _PAGE_SIZE])
        return {
            "offset": offset,
            "club_reads": [
                {
                    "book_id": str(book.pk),
                    "title": book.title,
                    "author": book.author,
                    "recommendation_count": book.recommendation_count,  # type: ignore[attr-defined]
                }
                for book in reads[offset : offset + _PAGE_SIZE]
            ],
            "recommendations": [self._detail(recommendation) for recommendation in page],
            "next_offset": offset + _PAGE_SIZE
            if recommendations.count() > offset + _PAGE_SIZE or reads.count() > offset + _PAGE_SIZE
            else None,
        }

    def execute_agent_change(
        self, book_club: domain.BookClub, actor: domain.User, command: RecommendationCommand
    ) -> dict[str, object]:
        """Validate with the same form as the book page, then add or remove one recommendation."""
        self._require_member(book_club, actor)
        if command.operation == "recommend":
            if command.book_id is None:
                message = "book_id is required."
                raise ValidationError(message)
            source_book = self._club_read(book_club, command.book_id)
            form = self._forms().BookRecommendationForm(
                {"title": command.title, "author": command.author, "url": command.url, "reason": command.reason},
                book_club=book_club,
                source_book=source_book,
                user=actor,
            )
            if not form.is_valid():
                raise ValidationError({name: list(errors) for name, errors in form.errors.items()})
            recommendation = domain.BookRecommendation.objects.recommend(
                book_club=book_club,
                source_book=source_book,
                user=actor,
                book_data=form.cleaned_data,
                reason=form.cleaned_data.get("reason") or "",
            )
            title = recommendation.recommended_book.title
            return {
                "summary": f"Recommended '{title}' to readers of '{source_book.title}'.",
                **self._detail(recommendation),
            }
        recommendation = (
            domain.BookRecommendation.objects.filter(book_club=book_club, pk=command.recommendation_id)
            .select_related("recommended_book", "source_book", "book_club")
            .first()
        )
        if recommendation is None:
            message = "That recommendation isn't in this club."
            raise ValidationError(message)
        if not recommendation.can_remove(actor):
            message = "Only the member who made this recommendation or a club admin can remove it."
            raise PermissionDenied(message)
        title, source_title = recommendation.recommended_book.title, recommendation.source_book.title
        recommendation_id = str(recommendation.pk)
        recommendation.remove()
        return {
            "summary": f"Removed the recommendation of '{title}' for readers of '{source_title}'.",
            "recommendation_id": recommendation_id,
        }
