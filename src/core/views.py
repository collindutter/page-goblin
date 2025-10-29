"""Core application views."""

from __future__ import annotations

import asyncio
import datetime
from typing import TYPE_CHECKING

from datastar_py.django import (
    DatastarResponse,
    ServerSentEventGenerator,
)
from django.http import HttpRequest
from django.template.response import TemplateResponse
from django.views.decorators.http import require_GET

if TYPE_CHECKING:
    from collections.abc import AsyncIterable

    from datastar_py.sse import DatastarEvent
    from django.http import HttpRequest


@require_GET
async def index_view(request: HttpRequest) -> TemplateResponse:
    """Render the main index page."""
    return TemplateResponse(
        request,
        "core/index.html",
        {},
    )


@require_GET
async def updates_view(_request: HttpRequest) -> DatastarResponse:
    """Render the updates page."""

    async def time_updates() -> AsyncIterable[DatastarEvent]:
        while True:
            yield ServerSentEventGenerator.patch_elements(
                f"""<span id="currentTime">{datetime.datetime.now(tz=datetime.UTC).isoformat()}"""
            )
            await asyncio.sleep(1)
            yield ServerSentEventGenerator.patch_signals(
                {"currentTime": f"{datetime.datetime.now(tz=datetime.UTC).isoformat()}"}
            )
            await asyncio.sleep(1)

    return DatastarResponse(time_updates())
