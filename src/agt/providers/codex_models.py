"""Which models a signed-in ChatGPT plan may actually use.

Hard-coding a model name is wrong twice over. It is *fragile* — ``gpt-5.1-codex``
reads like the obvious name, and the endpoint answers ``The 'gpt-5.1-codex'
model is not supported when using Codex with a ChatGPT account`` — and it is
*plan-dependent*, because the catalogue is a property of the account, not of
agt. Guessing produces the worst kind of error: authentication succeeded, the
request was well formed, and the user is told their subscription is unusable.

So the catalogue is asked for. ``GET /backend-api/codex/models`` needs a
``client_version`` query parameter (without it the endpoint answers ``400``
naming the missing field) and the same credential headers a model request uses.
It returns the slugs *this* account may use, with a ``visibility`` that hides
internal ones such as ``gpt-reserve``.

Discovery is optional and never fatal: a plan that cannot list models, a network
that is down, or a rejected token all fall back to the configured name, because
the point of this module is to make a working account work, not to add a new way
for a turn to fail. The result is cached per process — the list changes when the
plan does, not between turns.
"""

from __future__ import annotations

import json
import logging
import ssl
import urllib.error
import urllib.request
from typing import Any

from agt.providers.base import ProviderError

__all__ = ["CLIENT_VERSION", "KNOWN_MODELS", "discover", "pick_default", "public_models"]

logger = logging.getLogger(__name__)

#: What the catalogue endpoint wants in ``client_version``. The value is not
#: validated against a server-side list, but the parameter is mandatory.
CLIENT_VERSION = "0.174.0"

#: Last-resort names, measured working on a ``plus`` plan on 2026-12-06. Only
#: used when discovery is unavailable; the order is the endpoint's own priority.
KNOWN_MODELS: tuple[str, ...] = (
    "gpt-6.2-sol",
    "gpt-6.1-sol",
    "gpt-6-sol",
    "gpt-6-luna",
    "gpt-5.6-luna",
)

_CACHE: dict[str, list[dict[str, Any]]] = {}


def _catalogue_url(base_url: str) -> str:
    """The catalogue endpoint, derived from the model endpoint.

    ``base_url`` is the *inference* path (``…/backend-api/codex``), and the
    catalogue is a sibling of it. Keeping the derivation here means a gateway
    that mirrors the Codex API works without a second setting.
    """
    base = base_url.rstrip("/")
    for suffix in ("/responses", "/chat/completions"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return f"{base}/models?client_version={CLIENT_VERSION}"


def public_models(base_url: str, credential: Any, *, timeout: float = 20.0) -> list[dict[str, Any]]:
    """Every model this account may use, in the endpoint's order.

    ``credential`` is a :class:`~agt.providers.chatgpt.CodexCredential`; only its
    token and account id are read. Raises :class:`ProviderError` on any failure —
    :func:`discover` is the forgiving wrapper.
    """
    key = f"{base_url}|{credential.account_id}"
    cached = _CACHE.get(key)
    if cached is not None:
        return cached

    request = urllib.request.Request(_catalogue_url(base_url), method="GET")
    request.add_header("Authorization", f"Bearer {credential.access_token}")
    request.add_header("chatgpt-account-id", credential.account_id)
    request.add_header("Accept", "application/json")
    request.add_header("User-Agent", f"codex-cli/{CLIENT_VERSION}")
    context = ssl.create_default_context()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("detail") or ""
        except Exception:
            detail = ""
        raise ProviderError(
            f"could not list the models this plan may use: HTTP {exc.code}"
            + (f" ({detail})" if detail else "")
        ) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"could not list the models this plan may use: {exc}") from None
    except json.JSONDecodeError:
        raise ProviderError("the model catalogue was not JSON") from None

    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        raise ProviderError("the model catalogue carried no models list")
    entries = [m for m in models if isinstance(m, dict) and m.get("slug")]
    _CACHE[key] = entries
    return entries


def discover(base_url: str, credential: Any, *, timeout: float = 20.0) -> list[str] | None:
    """The plan's own selectable slugs, or ``None`` when they cannot be discovered.

    ``None`` and :data:`KNOWN_MODELS` mean different things, and the difference
    matters: ``None`` is *we do not know*, so the configured name must be tried
    as written; the fallback tuple is *we cannot ask, but these were measured to
    work*. Conflating them would silently rewrite a correct config.

    Never raises: a turn failing because the model *list* was unavailable would
    be a worse trade than trying the name the user configured.
    """
    try:
        entries = public_models(base_url, credential, timeout=timeout)
    except ProviderError as exc:
        logger.info("model discovery unavailable, keeping the configured model: %s", exc)
        return None
    slugs = [
        str(entry["slug"])
        for entry in entries
        # ``hide`` marks internal models (``gpt-reserve``, ``codex-auto-review``)
        # that the endpoint accepts but that are not offered to a user.
        if str(entry.get("visibility") or "list") != "hide"
    ]
    return slugs or None


def pick_default(configured: str, available: list[str]) -> str:
    """The configured name when the plan allows it, else the plan's first.

    The point is that a config written for one plan keeps working on another:
    rather than failing every turn with "model not supported", agt uses the
    catalogue's own first choice and says which one it picked.
    """
    if not available or configured in available:
        return configured
    return available[0]
