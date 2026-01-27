"""Book club serializers for the mobile API."""

from typing import ClassVar

from rest_framework import serializers

from core.models import Book, BookClub, BookClubMembership, User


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


class MemberSerializer(serializers.ModelSerializer[User]):
    """Serializer for book club member details."""

    profile_picture_url = serializers.SerializerMethodField()

    class Meta:
        """Meta options."""

        model = User
        fields: ClassVar = ["id", "username", "profile_picture_url"]

    def get_profile_picture_url(self, obj: User) -> str | None:
        """Get the profile picture URL."""
        return obj.get_profile_picture_url()


class MembershipSerializer(serializers.ModelSerializer[BookClubMembership]):
    """Serializer for book club membership with user details."""

    user = MemberSerializer(read_only=True)
    role_name = serializers.SerializerMethodField()
    is_admin = serializers.BooleanField(read_only=True)

    class Meta:
        """Meta options."""

        model = BookClubMembership
        fields: ClassVar = ["id", "user", "role_name", "is_admin", "status"]

    def get_role_name(self, obj: BookClubMembership) -> str:
        """Get the role name."""
        if obj.role:
            return obj.role.get_role_type_display()
        return "Member"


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


class BookClubDetailSerializer(serializers.ModelSerializer[BookClub]):
    """Serializer for book club detail view."""

    current_book = BookSummarySerializer(read_only=True)
    club_picture_url = serializers.SerializerMethodField()
    members = serializers.SerializerMethodField()

    class Meta:
        """Meta options."""

        model = BookClub
        fields: ClassVar = [
            "id",
            "name",
            "shortcode",
            "club_picture_url",
            "current_book",
            "members",
        ]

    def get_club_picture_url(self, obj: BookClub) -> str | None:
        """Get the club picture URL."""
        if obj.club_picture:
            return obj.club_picture.url
        return None

    def get_members(self, obj: BookClub) -> list:
        """Get the list of members with their details."""
        memberships = obj.memberships.select_related("user", "role").all()
        return MembershipSerializer(memberships, many=True).data  # type: ignore[return-value]
