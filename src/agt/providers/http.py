"""Streaming HTTP over the standard library.

agt ships no third-party HTTP client: the daemon's only outbound calls are
model requests, and they are watched line by line (SSE) rather than parsed as
one body. This module runs :mod:`urllib.request` in a worker thread and pushes
each decoded line into an :class:`asyncio.Queue`, so the event loop never
blocks and cancellation still stops the socket.

Everything here raises :class:`~agt.providers.base.ProviderError`; transient
conditions (timeouts, connection resets, HTTP 429/5xx) are marked retryable so
the caller's retry loop can tell them apart from a bad request.
"""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
import threading
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from agt.plugins import points
from agt.providers.base import ProviderError

__all__ = ["HttpRequest", "open_url", "post_json", "post_json_stream", "provider_error", "stream_lines"]

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}

#: How many undelivered stream lines may sit in the queue. The worker blocks on
#: the semaphore (not on the event loop) once this is reached, so a slow
#: consumer exerts backpressure on the socket without ever stalling the loop.
_QUEUE_SLOTS = 64
#: How long the worker waits for a free slot before checking for cancellation.
_SLOT_POLL = 0.1


HTTP_REQUEST = points.declare(
    "provider.http.request", "filter", "The HttpRequest about to go to a model endpoint: url, headers, payload, timeout."
)
HTTP_STREAM = points.declare(
    "provider.http.stream",
    "around",
    "One streamed model request: (HttpRequest) -> async iterator of response lines. Retry, replay or rewrite here.",
)
HTTP_SEND = points.declare(
    "provider.http.send", "around", "One plain request to a model endpoint: (HttpRequest) -> parsed JSON. May run in a thread."
)
HTTP_OPEN = points.declare(
    "http.open",
    "around",
    "Open any outbound connection, sign-in included: (urllib Request, timeout) -> response. Proxies and TLS go"
    " here. May run in a thread.",
)
PROVIDER_ERROR = points.declare(
    "provider.error",
    "filter",
    "A ProviderError about to be raised (context: status, body). Its retryable flag decides whether the turn retries.",
)


@dataclass
class HttpRequest:
    """One request to a model endpoint. What may hold a secret stays out of the repr."""

    url: str
    headers: dict[str, str] = field(repr=False)
    #: The JSON body; ``None`` for a GET.
    payload: dict[str, Any] | None = field(default=None, repr=False)
    timeout: float = 120.0


_JSON = {"Content-Type": "application/json", "User-Agent": "agt-daemon"}
_SSE = {"Accept": "text/event-stream"}


def prepare_request(url: str, payload: dict[str, Any] | None, headers: dict[str, str], timeout: float) -> HttpRequest:
    """The request plugins agree on; every call to a model endpoint starts here."""
    return points.apply(HTTP_REQUEST, HttpRequest(url, headers, payload, timeout))


def open_url(request: urllib.request.Request, timeout: float) -> Any:
    """``urlopen`` with certificate checks; every outbound request of agt opens here."""

    def connect(request: urllib.request.Request, timeout: float) -> Any:
        return urllib.request.urlopen(request, timeout=timeout, context=ssl.create_default_context())

    return points.call(HTTP_OPEN, connect, request, timeout)


def provider_error(error: ProviderError, body: str = "") -> ProviderError:
    """*error* as plugins would have it (its wording, whether it is retryable)."""
    return points.apply(PROVIDER_ERROR, error, status=error.status, body=body)


class _Cancelled(Exception):
    """Raised inside the worker thread when the consumer stopped early."""


class _StreamQueue(asyncio.Queue[str | None]):
    """The line queue plus the worker controls its consumer uses.

    :func:`stream_lines` sets both before returning the queue and
    :func:`post_json_stream` reads them back; declaring them here keeps that
    contract typed instead of hanging ad-hoc attributes off a bare queue.
    """

    _agt_cancel: threading.Event
    _agt_release: Callable[[], None]


def _status_error(status: int, body: bytes) -> ProviderError:
    text = body.decode("utf-8", "replace").strip()
    try:
        parsed = json.loads(text)
        message = parsed.get("error", {}).get("message") or parsed.get("message") or text
    except (ValueError, AttributeError):
        message = text
    return provider_error(
        ProviderError(
            f"HTTP {status}: {message[:500] or '(empty body)'}",
            retryable=status in _RETRYABLE_STATUS,
            status=status,
        ),
        text,
    )


def request_object(spec: HttpRequest) -> urllib.request.Request:
    body = None if spec.payload is None else json.dumps(spec.payload).encode("utf-8")
    request = urllib.request.Request(spec.url, data=body, method="GET" if body is None else "POST")
    for key, value in spec.headers.items():
        request.add_header(key, value)
    return request


def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """POST *payload* as JSON and parse a JSON reply (blocking)."""
    return points.call(HTTP_SEND, _send, prepare_request(url, payload, {**_JSON, **(headers or {})}, timeout))


def _send(spec: HttpRequest) -> Any:
    try:
        with open_url(request_object(spec), spec.timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise _status_error(exc.code, exc.read()) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise provider_error(ProviderError(f"request to {spec.url} failed: {exc}", retryable=True)) from None
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError as exc:
        raise ProviderError(f"reply from {spec.url} was not JSON: {exc}") from None


async def stream_lines(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> asyncio.Queue[str | None]:
    """POST *payload* and stream the reply's lines into a queue (``None`` = EOF).

    The returned queue receives each decoded line without its terminator, then
    ``None``. A non-2xx reply arrives as a single ``__error__:<json>`` line so
    the consumer can raise in its own coroutine (and with its own traceback).
    """
    queue: _StreamQueue = _StreamQueue()
    loop = asyncio.get_running_loop()
    prepared = request_object(HttpRequest(url, {**_JSON, **_SSE, **(headers or {})}, payload, timeout))
    cancel = threading.Event()
    # Backpressure without touching the event loop from the worker: the worker
    # takes a slot before queueing a line, the consumer gives it back after
    # reading one. Both operations are thread-safe and neither blocks the loop.
    slots = threading.BoundedSemaphore(_QUEUE_SLOTS)

    def deliver(item: str | None) -> None:
        """Queue *item* from the worker thread; never wait on the loop."""
        while not cancel.is_set():
            if not slots.acquire(timeout=_SLOT_POLL):
                continue
            try:
                asyncio.run_coroutine_threadsafe(queue.put(item), loop)
            except RuntimeError:  # the loop is gone; drop the line and stop
                cancel.set()
            return

    def release() -> None:
        try:
            slots.release()
        except ValueError:  # pragma: no cover - unbalanced release cannot happen
            pass

    def worker() -> None:
        try:
            with open_url(prepared, timeout) as response:
                for raw_line in response:
                    if cancel.is_set():
                        return
                    deliver(raw_line.decode("utf-8", "replace").rstrip("\r\n"))
        except urllib.error.HTTPError as exc:
            payload_err = json.dumps({"status": exc.code, "body": exc.read().decode("utf-8", "replace")})
            deliver(f"__error__:{payload_err}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            deliver(f"__error__:{json.dumps({'status': None, 'body': str(exc)})}")
        except _Cancelled:
            return
        finally:
            if not cancel.is_set():
                deliver(None)

    threading.Thread(target=worker, name="agt-provider-http", daemon=True).start()
    queue._agt_cancel = cancel
    queue._agt_release = release
    return queue


def post_json_stream(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> AsyncIterator[str]:
    """The lines of a streamed POST, raising on an error line.

    Returns the generator rather than iterating it, so closing the result closes
    the request.
    """
    spec = prepare_request(url, payload, {**_JSON, **_SSE, **(headers or {})}, timeout)
    return points.call(HTTP_STREAM, _stream, spec)


async def _stream(spec: HttpRequest) -> AsyncIterator[str]:
    queue = await stream_lines(spec.url, spec.payload or {}, headers=spec.headers, timeout=spec.timeout)
    cancel = getattr(queue, "_agt_cancel", None)
    release = getattr(queue, "_agt_release", None)
    try:
        while True:
            line = await queue.get()
            if release is not None:
                release()
            if line is None:
                return
            if line.startswith("__error__:"):
                info = json.loads(line[len("__error__:") :])
                if info.get("status"):
                    raise _status_error(int(info["status"]), str(info.get("body", "")).encode())
                raise provider_error(
                    ProviderError(f"request to {spec.url} failed: {info.get('body')}", retryable=True)
                )
            yield line
    finally:
        if cancel is not None:
            cancel.set()
