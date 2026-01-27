"""Authentication serializers for the mobile API."""

from typing import ClassVar

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from core.models import User

_User = get_user_model()


class UserSerializer(serializers.ModelSerializer[User]):
    """Serializer for user details."""

    profile_picture_url = serializers.SerializerMethodField()

    class Meta:
        """Meta options."""

        model = _User
        fields: ClassVar = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "goodreads_url",
            "profile_picture_url",
        ]
        read_only_fields: ClassVar = ["id", "profile_picture_url"]

    def get_profile_picture_url(self, obj: User) -> str | None:
        """Get the profile picture URL."""
        return obj.get_profile_picture_url()


class RegisterSerializer(serializers.ModelSerializer[User]):
    """Serializer for user registration."""

    password = serializers.CharField(
        write_only=True,
        required=True,
        validators=[validate_password],
        style={"input_type": "password"},
    )
    password_confirm = serializers.CharField(
        write_only=True,
        required=True,
        style={"input_type": "password"},
    )

    class Meta:
        """Meta options."""

        model = _User
        fields: ClassVar = ["username", "email", "password", "password_confirm"]

    def validate(self, attrs: dict) -> dict:
        """Validate that passwords match."""
        if attrs["password"] != attrs["password_confirm"]:
            msg = "Passwords do not match."
            raise serializers.ValidationError({"password_confirm": msg})
        return attrs

    def create(self, validated_data: dict) -> User:
        """Create and return a new user."""
        validated_data.pop("password_confirm")
        return _User.objects.create_user(
            username=validated_data["username"],
            email=validated_data["email"],
            password=validated_data["password"],
        )
