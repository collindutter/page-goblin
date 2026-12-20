"""Inspect the Sentry SDK's outbound envelopes without sending any network traffic."""

from typing import TYPE_CHECKING, cast
from uuid import uuid4

import httpx2
import pytest
import sentry_sdk
from django.core.asgi import get_asgi_application
from django.http import JsonResponse
from django.urls import path
from sentry_sdk.transport import Transport
from starlette.applications import Starlette
from starlette.routing import Mount

if TYPE_CHECKING:
    from starlette.types import ASGIApp


def _capture_request(request, _endpoint) -> JsonResponse:
    """Exercise Django request enrichment, exception capture, structured logs and tracing."""
    if request.method == "OPTIONS":
        sentry_sdk.capture_exception(ValueError(request.GET["code"]))
        return JsonResponse({"untraced": True})
    value = request.POST["code_verifier"]
    sentry_sdk.capture_exception(ValueError(value))
    sentry_sdk.logger.info("Received form value {value}", value=value)
    span = sentry_sdk.get_current_span()
    assert span is not None and span.containing_transaction is not None
    return JsonResponse({"sampled": span.containing_transaction.sampled})


urlpatterns = [path("<path:_endpoint>", _capture_request)]


class EnvelopeRecorder(Transport):
    """Retain the actual wire format produced by the configured SDK."""

    def __init__(self) -> None:
        """Capture each envelope before compression."""
        super().__init__()
        self.payloads: list[bytes] = []

    def capture_envelope(self, envelope):
        """Serialize the complete envelope, including any non-event items."""
        self.payloads.append(envelope.serialize())


@pytest.mark.asyncio
async def test_sensitive_request_envelopes(settings):
    """Reject sensitive transactions before profiling; don't export their errors or logs either."""
    settings.ROOT_URLCONF = __name__
    settings.MIDDLEWARE = []
    recorder = EnvelopeRecorder()
    options = sentry_sdk.get_client().options.copy()
    options.update(transport=recorder, dsn="https://public@example.invalid/1")
    # Production mounts Django under Starlette; Sentry wraps the outer ASGI application.
    app = Starlette(routes=[Mount("/", app=cast("ASGIApp", get_asgi_application()))])
    transport = httpx2.ASGITransport(app=app)
    credentials = {key: uuid4().hex for key in ("code", "code_verifier", "refresh_token")}
    with sentry_sdk.Client(**options) as client, sentry_sdk.isolation_scope() as scope:
        scope.set_client(client)
        for endpoint in ("/identity/o/api/token", "/accounts/google/login/callback/", "/mcp", "/mcp/"):
            response = await transport.handle_async_request(
                httpx2.Request(
                    "POST",
                    f"http://testserver{endpoint}",
                    data=credentials,
                    headers={"sentry-trace": f"{uuid4().hex}-0123456789abcdef-1"},
                )
            )
            await response.aread()
            assert response.json() == {"sampled": False}
        # OPTIONS skips the SDK's sampler, so its errors must be filtered by request URL.
        response = await transport.handle_async_request(
            httpx2.Request("OPTIONS", "http://testserver/identity/o/authorize", params={"code": credentials["code"]})
        )
        await response.aread()
        assert response.json() == {"untraced": True}
        client.flush()
        assert not any(
            kind in payload
            for payload in recorder.payloads
            for kind in (b'"type":"event"', b'"type":"transaction"', b'"type":"log"', b'"type":"profile')
        )

        response = await transport.handle_async_request(
            httpx2.Request("POST", "http://testserver/books/", data={"code_verifier": "ordinary-form-value"})
        )
        await response.aread()
        assert response.json() == {"sampled": True}

    wire = b"\n".join(recorder.payloads)
    assert all(marker.encode() not in wire for marker in credentials.values())
    for kind in (b'"type":"event"', b'"type":"transaction"', b'"type":"log"'):
        assert kind in wire
    assert b"ordinary-form-value" in wire
