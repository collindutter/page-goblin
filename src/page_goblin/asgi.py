"""Serve Django and authenticated MCP through the same ASGI application."""

import os
from importlib import import_module
from typing import TYPE_CHECKING

from django.core.asgi import get_asgi_application

if TYPE_CHECKING:
    from starlette.applications import Starlette

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "page_goblin.settings")


def create_application() -> Starlette:
    """Initialize Django before importing model-backed MCP tools."""
    django_application = get_asgi_application()
    return import_module("core.mcp_http").create_http_application(django_application)


application = create_application()
