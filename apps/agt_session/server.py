"""HTTP transport and entry point for the agt session API."""

import asyncio
import json
import logging
import os
from contextlib import aclosing
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from agt.auth.credentials import AuthError
from agt.providers.base import ProviderError
from agt.providers.chatgpt import CodexCredential
from agt_session.completion import DEFAULT_MODEL, InvalidRequest, available_models, generate, request_from
from agt_session.messages import anthropic_error, generate_message, request_from_messages
from agt_session.sessions import (
    BROWSER_PATTERN,
    KEY_PATTERN,
    BrowserSession,
    KeyErrorResponse,
    RenewalUnavailable,
    Sessions,
    SessionStore,
)

LOGGER = logging.getLogger("agt-session")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/signin.js": ("signin.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/prism.webp": ("prism.webp", "image/webp"),
    "/instrument-serif.woff2": ("instrument-serif.woff2", "font/woff2"),
}
MAX_REQUEST_BYTES = 2 * 1024 * 1024
COOKIE = "__Host-agt-session"


class HTTPError(Exception):
    def __init__(self, status: int, message: str, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


class Handler(BaseHTTPRequestHandler):
    sessions: Sessions

    def setup(self):
        super().setup()
        self.connection.settimeout(95)

    def log_message(self, format, *args):
        # The default access log includes the raw request target.
        return

    def headers_for(self, status: int, content_type: str, *, size=None, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        )
        if size is not None:
            self.send_header("Content-Length", str(size))
        if cookie is not None:
            key, lifetime = cookie
            self.send_header(
                "Set-Cookie", f"{COOKIE}={key}; Max-Age={lifetime}; Path=/; Secure; HttpOnly; SameSite=Strict"
            )
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()

    def json(self, status, value, *, cookie=None):
        encoded = json.dumps(value, ensure_ascii=True).encode()
        self.headers_for(status, "application/json", size=len(encoded), cookie=cookie)
        self.wfile.write(encoded)

    @staticmethod
    def error_value(status: int, message: str, code=None):
        kind = {401: "authentication_error", 429: "rate_limit_error"}.get(
            status, "api_error" if status >= 500 else "invalid_request_error"
        )
        return {"error": {"message": message, "type": kind, "param": None, "code": code}}

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def dispatch(self, method: str):
        path = urlsplit(self.path).path

        def send_error(status, message, code=None):
            value = (
                anthropic_error(status, message)
                if path == "/v1/messages"
                else self.error_value(status, message, code)
            )
            self.json(status, value)

        routes = {
            ("GET", "/healthz"): self.health,
            ("GET", "/auth/session"): self.session_state,
            ("POST", "/auth/start"): self.start,
            ("POST", "/auth/poll"): self.poll,
            ("POST", "/auth/logout"): self.logout,
            ("POST", "/auth/keys/create"): lambda: self.manage_key("create"),
            ("POST", "/auth/keys/rename"): lambda: self.manage_key("rename"),
            ("POST", "/auth/keys/reveal"): lambda: self.manage_key("reveal"),
            ("POST", "/auth/keys/revoke"): lambda: self.manage_key("revoke"),
            ("GET", "/v1/models"): self.models,
            ("POST", "/v1/chat/completions"): self.complete,
            ("POST", "/v1/messages"): self.messages,
        }
        try:
            if method == "GET" and path in ASSETS:
                name, content_type = ASSETS[path]
                raw = (Path(__file__).with_name("assets") / name).read_bytes()
                self.headers_for(200, content_type, size=len(raw))
                self.wfile.write(raw)
                return
            route = routes.get((method, path))
            if route is None:
                raise HTTPError(404, "Route not found.")
            # Browsers cannot set this header across origins without a successful preflight.
            if method == "POST" and path.startswith("/auth/") and self.headers.get("X-AGT-Session") != "1":
                raise HTTPError(403, "Use the agt sign-in page.")
            route()
        except HTTPError as exc:
            send_error(exc.status, str(exc), exc.code)
        except KeyErrorResponse as exc:
            send_error(exc.status, str(exc))
        except InvalidRequest as exc:
            send_error(400, str(exc))
        except ProviderError as exc:
            status = exc.status if exc.status in {400, 401, 403, 404, 429} else 502
            send_error(status, str(exc))
        except AuthError as exc:
            send_error(502, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            LOGGER.error(
                "Request failed on %s (%s)", path if (method, path) in routes else method, type(exc).__name__
            )
            send_error(503, "The session service is temporarily unavailable.")

    def cookie_key(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        key = cookie[COOKIE].value if COOKIE in cookie else ""
        return key if BROWSER_PATTERN.fullmatch(key) or KEY_PATTERN.fullmatch(key) else ""

    def browser_session(self, state: BrowserSession, *, set_cookie: bool = False):
        self.json(200, state.payload(), cookie=state.cookie() if set_cookie else None)

    def health(self):
        with self.sessions.store.transaction():
            pass
        self.json(200, {"status": "ok"})

    def session_state(self):
        self.browser_session(self.sessions.state(self.cookie_key()))

    def start(self):
        self.browser_session(self.sessions.start(self.cookie_key()), set_cookie=True)

    def poll(self):
        self.browser_session(self.sessions.poll(self.cookie_key()), set_cookie=True)

    def logout(self):
        self.sessions.logout(self.cookie_key())
        self.browser_session(BrowserSession(), set_cookie=True)

    def manage_key(self, action: str):
        self.json(200, self.sessions.manage_key(self.cookie_key(), action, self.read_body()))

    def credential(self, *, allow_api_key: bool = False) -> CodexCredential:
        scheme, _, bearer = self.headers.get("Authorization", "").partition(" ")
        key = self.headers.get("x-api-key", "") if allow_api_key else ""
        if not key and scheme.lower() == "bearer":
            key = bearer
        if not KEY_PATTERN.fullmatch(key):
            raise HTTPError(401, "Supply the session API key from the sign-in page.", "invalid_api_key")
        try:
            credential = self.sessions.credential(key)
        except RenewalUnavailable:
            raise HTTPError(503, "ChatGPT could not renew the session. Try again.") from None
        if credential is None:
            raise HTTPError(401, "This API key is revoked or has no active session.", "invalid_api_key")
        return credential

    def models(self):
        models = [DEFAULT_MODEL, *available_models(self.credential())]
        self.json(
            200,
            {
                "object": "list",
                "data": [
                    {
                        "id": model,
                        "object": "model",
                        "created": 0,
                        "owned_by": "agt" if model == DEFAULT_MODEL else "openai",
                    }
                    for model in models
                ],
            },
        )

    def read_body(self):
        if self.headers.get_content_type() != "application/json":
            raise HTTPError(415, "Send application/json.")
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HTTPError(411, "Content-Length is required.") from None
        if size > MAX_REQUEST_BYTES:
            raise HTTPError(413, "Request body is too large.")
        try:
            value = json.loads(self.rfile.read(max(0, size)))
        except (ValueError, RecursionError):
            raise HTTPError(400, "Send a JSON object.") from None
        if not isinstance(value, dict):
            raise HTTPError(400, "Send a JSON object.")
        return value

    def resolve_model(self, model: str, credential: CodexCredential) -> str:
        models = available_models(credential)
        if model == DEFAULT_MODEL:
            return models[0]
        if model not in models:
            raise HTTPError(
                404, "That model is unavailable for this session. See /v1/models.", "model_not_found"
            )
        return model

    def complete(self):
        credential = self.credential()
        request, model, stream, include_usage = request_from(self.read_body())
        model = self.resolve_model(model, credential)
        asyncio.run(
            self.deliver(
                generate(request, model, credential, stream=stream, include_usage=include_usage),
                stream=stream,
            )
        )

    def messages(self):
        credential = self.credential(allow_api_key=True)
        request, model, stream = request_from_messages(self.read_body())
        model = self.resolve_model(model, credential)
        asyncio.run(
            self.deliver(
                generate_message(request, model, credential, stream=stream),
                stream=stream,
                named_events=True,
            )
        )

    async def deliver(self, responses, *, stream, named_events=False):
        async with aclosing(responses):
            first = await anext(responses)
            if not stream:
                self.json(200, first)
                LOGGER.info(
                    "Anthropic message returned successfully"
                    if named_events
                    else "Chat completion returned successfully"
                )
                return
            self.headers_for(200, "text/event-stream; charset=utf-8")
            self.sse(first, named=named_events)
            completed = True
            try:
                async for response in responses:
                    self.sse(response, named=named_events)
            except ProviderError as exc:
                completed = False
                # SSE headers are already sent; carry upstream status in the error event.
                status = exc.status or 502
                error = (
                    anthropic_error(status, str(exc)) if named_events else self.error_value(status, str(exc))
                )
                self.sse(error, named=named_events)
            if not named_events:
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            if completed:
                LOGGER.info(
                    "Streamed Anthropic message returned successfully"
                    if named_events
                    else "Streamed chat completion returned successfully"
                )

    def sse(self, value, *, named=False):
        event = f"event: {value['type']}\n".encode() if named else b""
        self.wfile.write(event + b"data: " + json.dumps(value).encode() + b"\n\n")
        self.wfile.flush()


def create_server(address: tuple[str, int], store: SessionStore) -> ThreadingHTTPServer:
    store.initialize()

    class SessionHandler(Handler):
        sessions = Sessions(store)

    return ThreadingHTTPServer(address, SessionHandler)


def serve():
    from agt_session.store import MySQLStore

    logging.basicConfig(level=logging.INFO)
    address = (os.environ.get("AGT_SESSION_HOST", "0.0.0.0"), int(os.environ.get("PORT", "8080")))
    with create_server(address, MySQLStore()) as server:
        server.serve_forever()
