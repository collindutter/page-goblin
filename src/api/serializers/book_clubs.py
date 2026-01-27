"""Book club serializers for the mobile API."""

from typing import ClassVar

from rest_framework import serializers

from core.models import Book, BookClub


class BookSummarySerializer(serializers.ModelSerializer[Book]):
    """Minimal book serializer for nested use."""

    cover_url = serializers.SerializerMethodField()

    class Meta:
        """Meta options."""

        model = Book
        fields: ClassVar = ["id", "title", "author", "cover_url"]

    def get_cover_url(self, obj: Book) -> str:
        """Get the medium cover URL."""
        return obj.cover_url_medium


class BookClubListSerializer(serializers.ModelSerializer[BookClub]):
    """Serializer for book club list view."""

    member_count = serializers.SerializerMethodField()
    current_book = BookSummarySerializer(read_only=True)
    club_picture_url = serializers.SerializerMethodField()

    class Meta:
        """Meta options."""

        model = BookClub
        fields: ClassVar = [
            "id",
            "name",
            "shortcode",
            "club_picture_url",
            "member_count",
            "current_book",
        ]

    def get_member_count(self, obj: BookClub) -> int:
        """Get the number of members in the club."""
        return obj.members.count()

    def get_club_picture_url(self, obj: BookClub) -> str | None:
        """Get the club picture URL."""
        if obj.club_picture:
            return obj.club_picture.url
        return None
