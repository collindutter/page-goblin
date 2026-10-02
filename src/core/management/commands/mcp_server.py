"""Run a personal MCP v2 stdio server without writing text to protocol stdout."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from django.core.management.base import BaseCommand, CommandError
from mcp.server.mcpserver.exceptions import ToolError

from core.mcp_server import create_server, load_identity
from core.models import User

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    """Bind a stdio session to one active member and an explicit club UUID."""

    help = "Run the personal PageGoblin MCP stdio server."
    requires_system_checks = ()

    def add_arguments(self, parser: CommandParser) -> None:
        """Require identity at process startup, never from tool arguments."""
        parser.add_argument("--username", required=True)
        parser.add_argument("--club", required=True, help="Book club UUID")

    def handle(self, **options: str) -> None:
        """Validate startup identity and hand protocol stdout exclusively to MCP."""
        try:
            club_id = uuid.UUID(options["club"])
        except (ValueError, TypeError, AttributeError) as error:
            message = "--club must be a valid club UUID."
            raise CommandError(message) from error
        actor = User.objects.filter(username=options["username"], is_active=True, is_demo=False).first()
        if actor is None:
            message = "An active, non-demo club member is required."
            raise CommandError(message)
        try:
            load_identity(actor.pk, club_id)
        except ToolError as error:
            raise CommandError(str(error)) from error
        create_server(actor.pk, club_id).run(transport="stdio")
