"""Small bounded JSON transport for reviewed mail adapters.

Only trusted adapter code constructs requests. No default network transport,
browser proxy, provider URL from a model, credentials or live registration.
A future admitted adapter owns fixed origin/operation mapping and TLS,
authentication and no-retry transport construction. The qualification
fixture uses an injected HTTPX transport at a reserved .invalid origin.
"""
import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from uuid import UUID

import httpx

MAX_REQUEST_BYTES = 65536
MAX_RESPONSE_BYTES = 65536
REQUEST_SECONDS = 3.0
_SEGMENT = re.compile(r"[A-Za-z0-9_-]{1,200}")


class ExchangeUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Mail exchange unavailable.")


class ExchangeTimeout(ExchangeUnavailable):
    """Bounded request exceeded its time budget."""


class ExchangeStatus(ExchangeUnavailable):
    """Numeric HTTP status only; never retain provider response/error text."""
    def __init__(self, status: int):
        super().__init__()
        self.status = status


@dataclass(frozen=True, slots=True)
class JSONResponse:
    status: int
    data: dict = field(repr=False)
    evidence_sha256: str = field(repr=False)


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ExchangeUnavailable()
        result[k] = v
    return result


def _nonfinite(_):
    raise ExchangeUnavailable()


class BoundedMailHTTP:
    """A single request at the trusted adapter's exact origin.

    Each invocation uses a fresh explicit transport. The adapter factory
    must not supply hidden retries, redirects or credential forwarding.
    No arbitrary caller-supplied headers or URLs are accepted at request().
    """

    def __init__(self, *, origin: str, transport_factory: Callable[[], httpx.AsyncBaseTransport]):
        try:
            url = httpx.URL(origin)
        except (httpx.InvalidURL, TypeError):
            raise ExchangeUnavailable() from None
        if (not url.host or url.userinfo or url.path != "/" or url.query or url.fragment
                or (url.scheme != "https" and not (
                    url.scheme == "http" and url.host.endswith(".invalid")))):
            raise ExchangeUnavailable()
        if not callable(transport_factory):
            raise ExchangeUnavailable()
        self._origin = url
        self._factory = transport_factory

    async def request(self, *, method: str, segments: tuple[str, ...],
                      deadline: datetime, payload: dict | None = None,
                      query: tuple[tuple[str, str], ...] = (),
                      idempotency_key: UUID | None = None) -> JSONResponse:
        if (method not in ("GET", "POST") or type(segments) is not tuple
                or not 1 <= len(segments) <= 8
                or any(type(s) is not str or not _SEGMENT.fullmatch(s) for s in segments)
                or (method == "GET" and payload is not None)
                or (method == "POST" and type(payload) is not dict)
                or not isinstance(deadline, datetime) or deadline.utcoffset() is None
                or (idempotency_key is not None and (method != "POST" or type(idempotency_key) is not UUID))
                or type(query) is not tuple or len(query) > 4):
            raise ExchangeUnavailable()
        # Closed operation query shapes: original receipt and first
        # bounded Nylas source inspection. No arbitrary filters or URL.
        if query:
            if (method != "GET" or any(type(pair) is not tuple or len(pair) != 2
                    or any(type(v) is not str for v in pair) for pair in query)):
                raise ExchangeUnavailable()
            args = dict(query)
            if len(args) != len(query):
                raise ExchangeUnavailable()
            receipt = (set(args) == {"fields", "thread_id", "in", "limit"}
                       and args["fields"] == "include_headers" and args["limit"] == "20"
                       and _SEGMENT.fullmatch(args["thread_id"]) and _SEGMENT.fullmatch(args["in"]))
            source = (set(args) == {"fields", "thread_id", "limit"}
                      and args["fields"] == "include_basic_headers" and args["limit"] == "20"
                      and _SEGMENT.fullmatch(args["thread_id"]))
            metadata = (args == {"limit": "50"} or args == {"limit": "20"}
                        or args == {"limit": "1"})
            if not (receipt or source or metadata):
                raise ExchangeUnavailable()
        try:
            content = None if payload is None else json.dumps(
                payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                allow_nan=False).encode("ascii")
            if content is not None and len(content) > MAX_REQUEST_BYTES:
                raise ExchangeUnavailable()
            url = self._origin.copy_with(path="/" + "/".join(segments))
            if query:
                url = url.copy_with(params=query)
            budget = min(REQUEST_SECONDS, (deadline - datetime.now(timezone.utc)).total_seconds())
            if budget <= 0:
                raise ExchangeUnavailable()
            transport = self._factory()
            if not isinstance(transport, httpx.AsyncBaseTransport):
                raise ExchangeUnavailable()
            headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
            if content is not None:
                headers["Content-Type"] = "application/json"
            if idempotency_key is not None:
                headers["Idempotency-Key"] = str(idempotency_key)
            async with asyncio.timeout(budget):
                async with httpx.AsyncClient(transport=transport, trust_env=False,
                                             follow_redirects=False,
                                             timeout=httpx.Timeout(budget)) as client:
                    # The factory is trusted, but the actual request cannot
                    # start after a known expired wall-clock deadline.
                    if datetime.now(timezone.utc) >= deadline:
                        raise ExchangeUnavailable()
                    async with client.stream(method, url, headers=headers, content=content) as response:
                        if response.status_code not in (200, 202):
                            raise ExchangeStatus(response.status_code)
                        if response.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                            raise ExchangeUnavailable()
                        if response.headers.get("content-encoding", "identity").lower() != "identity":
                            raise ExchangeUnavailable()
                        declared = response.headers.get("content-length")
                        if declared is not None and (
                                not re.fullmatch(r"[0-9]{1,10}", declared) or int(declared) > MAX_RESPONSE_BYTES):
                            raise ExchangeUnavailable()
                        body = bytearray()
                        async for chunk in response.aiter_raw():
                            if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise ExchangeUnavailable()
                            body.extend(chunk)
                        if declared is not None and len(body) != int(declared):
                            raise ExchangeUnavailable()
                        data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique,
                                          parse_constant=_nonfinite)
                        if type(data) is not dict or datetime.now(timezone.utc) >= deadline:
                            raise ExchangeUnavailable()
                        return JSONResponse(response.status_code, data, sha256(body).hexdigest())
        except (httpx.TimeoutException, TimeoutError):
            raise ExchangeTimeout() from None
        except (httpx.HTTPError, httpx.InvalidURL, UnicodeError,
                ValueError, TypeError, RecursionError):
            raise ExchangeUnavailable() from None
