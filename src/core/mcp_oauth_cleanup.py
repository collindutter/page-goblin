"""Scheduled housekeeping for allauth credentials and club grant families."""

import logging

from allauth.idp.oidc.models import Token
from django.db import transaction
from django.db.models import Q
from django.db.models.fields.json import KT

from core.models import MCPClubGrant

logger = logging.getLogger(__name__)


@transaction.atomic
def cleanup_expired_oauth_grants() -> None:
    """Remove expired credentials, then bindings that can no longer authorize anything."""
    expired, _ = Token.objects.expired().delete()
    # Use the rows left by the DELETE, not a later clock reading. An exchange holding
    # a credential lock at expiry must finish before we can remove its binding.
    active_families = (
        Token.objects.filter(
            Q(type__in=(Token.Type.ACCESS_TOKEN, Token.Type.REFRESH_TOKEN))
            | Q(type=Token.Type.AUTHORIZATION_CODE, data__claimed=False)
        )
        .annotate(family_id=KT("data__grant_id"))
        .filter(family_id__isnull=False)
        .values("family_id")
    )
    # Lock the binding before cascading to its replay markers, just as rotation and
    # replay do. Leave families locked by another request for the next run.
    inactive = MCPClubGrant.objects.exclude(pk__in=active_families).select_for_update(skip_locked=True).values("pk")
    _, deleted = MCPClubGrant.objects.filter(pk__in=inactive).delete()
    logger.info(
        "Removed %d expired OAuth tokens and %d inactive club grants", expired, deleted.get("core.MCPClubGrant", 0)
    )
