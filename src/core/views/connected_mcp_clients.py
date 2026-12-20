"""Member-facing management of MCP client grants."""

from __future__ import annotations

from typing import TYPE_CHECKING

from allauth.idp.oidc.models import Client, Token
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET, require_POST

from core.mcp_oauth import resource_url
from core.models import MCPClubGrant

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponseRedirect


_ACCESS_AND_REFRESH = (Token.Type.ACCESS_TOKEN, Token.Type.REFRESH_TOKEN)


@require_GET
@login_required
def connected_mcp_clients_view(request: HttpRequest) -> TemplateResponse:
    """List clients with an access token, refresh token or pending code for this account."""
    grants = Token.objects.valid().filter(
        Q(type__in=_ACCESS_AND_REFRESH) | Q(type=Token.Type.AUTHORIZATION_CODE, data__claimed=False),
        user_id=request.user.pk,
    )
    clients = Client.objects.filter(pk__in=grants.values("client_id")).only("name").order_by("name", "pk")
    return TemplateResponse(request, "core/connected_mcp_clients.html", {"clients": clients, "mcp_url": resource_url()})


@require_POST
@login_required
@transaction.atomic
def revoke_mcp_client_view(request: HttpRequest, client_id: str) -> HttpResponseRedirect:
    """Revoke this user's grants across all clubs for one client without unregistering it."""
    Token.objects.filter(
        user_id=request.user.pk, client_id=client_id, type__in=(*_ACCESS_AND_REFRESH, Token.Type.AUTHORIZATION_CODE)
    ).delete()
    MCPClubGrant.objects.filter(membership__user_id=request.user.pk, client_id=client_id).delete()
    return redirect("account_mcp_clients")
