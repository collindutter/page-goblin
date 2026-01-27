"""API views for mobile client."""

from typing import ClassVar

from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from api.serializers import RegisterSerializer, UserSerializer
from core.models import User


class RegisterView(generics.CreateAPIView):
    """Register a new user and return JWT tokens."""

    serializer_class = RegisterSerializer
    permission_classes: ClassVar = [AllowAny]

    def create(self, request: Request, *args: object, **kwargs: object) -> Response:  # noqa: ARG002
        """Create user and return tokens."""
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        # Generate JWT tokens for the new user
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "user": UserSerializer(user).data,
                "tokens": {
                    "refresh": str(refresh),
                    "access": str(refresh.access_token),
                },
            },
            status=status.HTTP_201_CREATED,
        )


class CurrentUserView(generics.RetrieveAPIView):
    """Get the current authenticated user's details."""

    serializer_class = UserSerializer
    permission_classes: ClassVar = [IsAuthenticated]

    def get_object(self) -> User:
        """Return the current user."""
        return self.request.user  # type: ignore[return-value]
