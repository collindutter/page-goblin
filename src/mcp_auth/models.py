"""Immutable approval snapshots and hashed, durable credential family history."""

import uuid

from allauth.idp.oidc.models import Token
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.models import BookClub


class Grant(models.Model):
    """One explicit approval, shared by its code and every rotated token."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    client = models.ForeignKey("allauth_idp_oidc.Client", on_delete=models.CASCADE)
    club_ids = models.JSONField()
    scopes = models.JSONField()
    resource = models.URLField(max_length=500)
    created_at = models.DateTimeField(default=timezone.now)
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        """Identify the approval without exposing credentials."""
        return str(self.pk)

    def get_club_names(self) -> list[str]:
        """Resolve the approved clubs for the connection's account page."""
        return list(BookClub.objects.filter(pk__in=self.club_ids).order_by("name").values_list("name", flat=True))

    def revoke(self) -> None:
        """Revoke all access and refresh tokens, retaining replay evidence."""
        Grant.objects.filter(pk=self.pk, revoked_at__isnull=True).update(revoked_at=timezone.now())
        Token.objects.filter(hash__in=self.credentials.values("hash")).delete()


class Credential(models.Model):
    """Hashed code/token ledger; consumed refresh rows survive allauth rotation."""

    grant = models.ForeignKey(Grant, on_delete=models.CASCADE, related_name="credentials")
    hash = models.CharField(max_length=255, unique=True)
    kind = models.CharField(max_length=2, choices=Token.Type.choices)
    consumed_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()

    def __str__(self) -> str:
        """Identify credential type without exposing its hash."""
        return f"{self.kind} for {self.grant_id}"
