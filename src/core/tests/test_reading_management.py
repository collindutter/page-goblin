"""Real ORM reading eligibility, privacy and shared web visibility contracts."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Book,
    BookClub,
    BookClubConfiguration,
    BookClubCurrentBookHistory,
    BookClubMembership,
    BookClubRating,
)
from core.reading_commands import ReadingCommand

pytestmark = pytest.mark.django_db


@pytest.fixture
def current_reading(book_club, book):
    """Set a current book without invoking any management or scheduler path."""
    BookClub.objects.filter(pk=book_club.pk).update(current_book=book)
    book_club.refresh_from_db()
    return book_club


@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("own_rating", [None, 4.5])
def test_shared_visibility_and_book_detail(
    user, other_user, other_membership, current_reading, book, client, early, own_rating
):
    """An actual web detail request and ORM projection use the same numeric-rating gate."""
    club = current_reading
    BookClubConfiguration.objects.filter(book_club=club).update(show_ratings_before_closed=early)
    club.refresh_from_db()
    BookClubRating.objects.create(book_club=club, book=book, rated_by_user=other_user, rating=3.7)
    BookClubRating.objects.create(book_club=club, book=book, rated_by_user=user, rating=own_rating, reading_progress=50)
    visible = early and own_rating is not None
    assert club.are_ratings_visible_to_user(book, user) is visible
    record = BookClubRating.objects.inspect_for_agent(club, user)["books"][0]
    assert record["ratings_visible"] is visible
    assert record["own_status"]["rating"] == own_rating
    assert record["own_status"]["progress"] == 50
    assert ("average_rating" in record) is visible
    assert ("ratings" in record) is visible
    assert ("rating_count" in record) is visible
    client.force_login(user)
    response = client.get(reverse("book_detail", kwargs={"book_club_id": club.pk, "book_id": book.pk}))
    assert response.status_code == 200
    assert response.context["ratings_visible"] is visible
    if not visible:
        assert response.context["all_ratings"] == []
        assert response.context["average_rating"] is None
        assert response.context["ratings_count"] == 0
    else:
        assert record["average_rating"] == pytest.approx(4.1)
        assert response.context["average_rating"] == pytest.approx(4.1)


def test_current_unrated_member_cannot_see_early_ratings(user, other_user, current_reading, book, client):
    """No own record (as distinct from progress-only) also hides ratings in web and ORM."""
    club = current_reading
    BookClubConfiguration.objects.filter(book_club=club).update(show_ratings_before_closed=True)
    club.refresh_from_db()
    BookClubRating.objects.create(book_club=club, book=book, rated_by_user=other_user, rating=2.5)
    record = BookClubRating.objects.inspect_for_agent(club, user)["books"][0]
    assert record["own_status"] is None
    assert record["ratings_visible"] is False
    assert "ratings" not in record
    assert "average_rating" not in record
    client.force_login(user)
    response = client.get(reverse("book_detail", kwargs={"book_club_id": club.pk, "book_id": book.pk}))
    assert response.context["ratings_visible"] is False
    assert response.context["all_ratings"] == []


@pytest.mark.parametrize("early", [True, False])
def test_closed_history_scopes_ratings_and_normalizes(user, other_user, book_club, book, early):
    """The same global book's other-club rating cannot change a club's history aggregate."""
    foreign = BookClub.objects.create_with_admin(name="Secret", admin_user=other_user)
    BookClubRating.objects.create(book_club=foreign, book=book, rated_by_user=other_user, rating=0.5)
    BookClubCurrentBookHistory.objects.create(
        book_club=book_club, book=book, set_by_user=user, closed_at=timezone.now() - timedelta(days=2)
    )
    BookClubRating.objects.create(book_club=book_club, book=book, rated_by_user=other_user, rating=4.0)
    BookClubRating.objects.create(
        book_club=book_club, book=book, rated_by_user=user, rating=9.0, rating_scale="ten_point"
    )
    BookClubConfiguration.objects.filter(book_club=book_club).update(show_ratings_before_closed=early)
    book_club.refresh_from_db()
    record = BookClubRating.objects.inspect_for_agent(book_club, user)["books"][0]
    assert record["ratings_visible"] is True
    assert record["average_rating"] == pytest.approx(4.25)
    assert record["rating_count"] == 2
    assert record["closed_at"] is not None
    assert record["can_rate"] is False
    assert record["can_update_progress"] is False
    assert len(record["ratings"]) == 2


def test_history_reads_never_close_stale_entries(user, book_club, book, meeting):
    """Inspection issues only SELECTs even when the web getter would close a stale previous book."""
    entry = BookClubCurrentBookHistory.objects.create(book_club=book_club, book=book, set_by_user=user)
    with CaptureQueriesContext(connection) as queries:
        result = BookClubRating.objects.inspect_for_agent(book_club, user)
    assert result["books"][0]["book_id"] == str(book.pk)
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in queries)
    entry.refresh_from_db()
    assert entry.closed_at is None


def test_history_pagination_and_deduplication(user, book_club):
    """Pages are bounded, stable and unique despite multiple history periods per book."""
    books = [Book.objects.create(title=f"History {index}", author="Author") for index in range(23)]
    entries = [
        BookClubCurrentBookHistory(book_club=book_club, book=book, set_by_user=user, closed_at=timezone.now())
        for book in books
        for _period in range(2)
    ]
    BookClubCurrentBookHistory.objects.bulk_create(entries)
    first = BookClubRating.objects.inspect_for_agent(book_club, user)
    second = BookClubRating.objects.inspect_for_agent(book_club, user, offset=first["next_offset"])
    assert len(first["books"]) == 20
    assert len(second["books"]) == 3
    assert second["next_offset"] is None
    ids = [record["book_id"] for record in first["books"] + second["books"]]
    assert len(set(ids)) == 23
    assert first == BookClubRating.objects.inspect_for_agent(book_club, user)
    with pytest.raises(ValidationError):
        BookClubRating.objects.inspect_for_agent(book_club, user, offset=-1)
    with pytest.raises(ValidationError):
        BookClubRating.objects.inspect_for_agent(book_club, user, offset=10001)


@pytest.mark.parametrize("denial", ["inactive", "demo", "removed", "superuser"])
def test_domain_membership_required_for_reads_and_writes(user, current_reading, book, denial):
    """Calling the shared manager directly cannot bypass fresh membership checks."""
    if denial == "inactive":
        type(user).objects.filter(pk=user.pk).update(is_active=False)
    elif denial == "demo":
        type(user).objects.filter(pk=user.pk).update(is_demo=True)
    else:
        BookClubMembership.objects.filter(user=user, book_club=current_reading).delete()
        if denial == "superuser":
            type(user).objects.filter(pk=user.pk).update(is_superuser=True)
    with pytest.raises(PermissionDenied):
        BookClubRating.objects.inspect_for_agent(current_reading, user)
    with pytest.raises(PermissionDenied):
        BookClubRating.objects.execute_agent_change(
            current_reading, user, ReadingCommand(operation="progress", book_id=book.pk, progress=30)
        )
    assert not BookClubRating.objects.exists()


@pytest.mark.parametrize(
    "scale,value", [("five_star", 0), ("five_star", 5.1), ("ten_point", -0.1), ("ten_point", 10.1), ("ten_point", 7.25)]
)
def test_manager_uses_web_scale_validation(user, current_reading, book, scale, value):
    """Neither range nor precision restrictions are duplicated or rounded by the adapter."""
    BookClubConfiguration.objects.filter(book_club=current_reading).update(rating_scale_type=scale)
    with pytest.raises(ValidationError):
        BookClubRating.objects.execute_agent_change(
            current_reading, user, ReadingCommand(operation="rate", book_id=book.pk, rating=value)
        )
    assert not BookClubRating.objects.exists()


def test_upcoming_meeting_rating_but_not_progress(user, book_club, book, upcoming_meeting):
    """Existing can_rate_book eligibility includes scheduled books, but progress remains current-only."""
    assert not BookClubRating.objects.execute_agent_change(
        book_club, user, ReadingCommand(operation="rate", book_id=book.pk, rating=4.0)
    )["own_status"]["progress"]
    with pytest.raises(ValidationError, match="current book"):
        BookClubRating.objects.execute_agent_change(
            book_club, user, ReadingCommand(operation="progress", book_id=book.pk, progress=40)
        )
    resolved = BookClubRating.objects.inspect_for_agent(book_club, user, book_id=book.pk)["books"][0]
    assert resolved["can_rate"] is True


def test_reading_manager_selects_latest_same_book_period(user, book_club, book, repeated_reading_history):
    """Deduplication retains the newest period's ID and both timestamps, including UUID ties."""
    result = BookClubRating.objects.inspect_for_agent(book_club, user)
    assert len(result["books"]) == 1
    entry = result["books"][0]
    assert entry["book_id"] == str(book.pk)
    assert entry["history_entry_id"] == str(repeated_reading_history.pk)
    assert entry["set_at"] == repeated_reading_history.set_at.isoformat()
    assert entry["closed_at"] == repeated_reading_history.closed_at.isoformat()
