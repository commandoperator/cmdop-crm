"""Owner-only Nylas configuration diagnostic; metadata GETs, no mailbox bodies.

A deliberately small app/key/connector/grant/folder health check, not a public
endpoint or an enrollment operation. The caller must have authority over
the entire application metadata. Future UI actions must use the same
bounded, sanitized result behind an authenticated owner scope.
"""
import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import stat
from uuid import UUID

import httpx
from pydantic import SecretStr

from .http_transport import BoundedMailHTTP, ExchangeUnavailable, ExchangeStatus, ExchangeTimeout

ORIGINS = {"us": "https://api.us.nylas.com", "eu": "https://api.eu.nylas.com"}
LIMIT = 20
PROVIDERS = frozenset(("google", "microsoft", "imap", "icloud", "yahoo",
                       "ews", "zoom", "nylas", "virtual-calendar"))


class HealthUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Nylas health check unavailable.")


def read_key_file(path):
    """Read one private raw key; no dotenv execution, logging or env dump."""
    try:
        p = Path(path)
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_uid != os.geteuid() or info.st_nlink != 1
                    or not 0 < info.st_size <= 4096):
                raise HealthUnavailable()
            value = f.read(4097).decode("ascii").strip("\r\n")
        if not 0 < len(value) <= 4096 or any(not 32 < ord(c) < 127 for c in value):
            raise HealthUnavailable()
        return SecretStr(value)
    except (OSError, UnicodeError, ValueError):
        raise HealthUnavailable() from None


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except (ValueError, TypeError):
        return False


class _MetadataTransport(httpx.AsyncBaseTransport):
    """Attach the key only to one exact, predefined metadata GET."""

    def __init__(self, *, url, key, inner):
        self.url, self.key, self.inner = url, key, inner

    async def handle_async_request(self, request):
        if (request.method != "GET" or request.url != self.url
                or request.url.raw_path != self.url.raw_path
                or request.content != b"" or request.headers.get("host") != self.url.host
                or any(x in request.headers for x in ("authorization", "cookie", "proxy-authorization"))):
            raise ExchangeUnavailable()
        request.headers["Authorization"] = "Bearer " + self.key.get_secret_value()
        try:
            return await self.inner.handle_async_request(request)
        finally:
            request.headers.pop("Authorization", None)

    async def aclose(self):
        await self.inner.aclose()


async def _metadata(region, key, factory, segments, query, deadline):
    origin = ORIGINS[region]
    url = httpx.URL(origin).copy_with(path="/" + "/".join(segments))
    if query:
        url = url.copy_with(params=query)
    def transport():
        inner = factory()
        if not isinstance(inner, httpx.AsyncBaseTransport):
            raise ExchangeUnavailable()
        return _MetadataTransport(url=url, key=key, inner=inner)
    http = BoundedMailHTTP(origin=origin, transport_factory=transport)
    result = await http.request(method="GET", segments=segments, deadline=deadline, query=query)
    if result.status != 200:
        raise ExchangeUnavailable()
    return result.data


def _rows(data, limit):
    rows = data.get("data")
    if (type(rows) is not list or len(rows) > limit
            or any(type(row) is not dict for row in rows)):
        raise HealthUnavailable()
    return rows


def _status(error):
    if isinstance(error, ExchangeTimeout):
        return "timed_out"
    if isinstance(error, ExchangeStatus):
        if error.status == 401:
            return "authentication_rejected"
        if error.status == 403:
            return "permission_denied"
        if error.status == 429:
            return "rate_limited"
        if error.status == 404:
            return "not_available"
    return "unavailable"


def _provider_counts(rows):
    result = {}
    for row in rows:
        provider = row.get("provider")
        if type(provider) is not str or provider not in PROVIDERS:
            provider = "other"
        result[provider] = result.get(provider, 0) + 1
    return result


async def diagnose(*, key, region, transport_factory, selected_google_grant=None):
    """Return only fixed health codes and counts. At most six metadata GETs.

    Explicit auto discovery tries the other official region only after 401.
    Prefer a configured region. No guessed grant when several exist, no
    message/attachment access, no writes, no automatic retry or enrollment.
    """
    if (not isinstance(key, SecretStr) or region not in ("us", "eu", "auto")
            or not callable(transport_factory)
            or (selected_google_grant is not None and not _uuid(selected_google_grant))):
        raise HealthUnavailable()
    value = key.get_secret_value()
    if not 0 < len(value) <= 4096 or any(not 32 < ord(c) < 127 for c in value):
        raise HealthUnavailable()
    report = {"schema": "crm.nylas.health.v1", "checked_at": datetime.now(timezone.utc).isoformat(),
              "region": None, "key": "not_checked", "application_environment": "not_checked",
              "callback_count": None, "connectors": "not_checked",
              "connector_counts": {}, "grant_inventory": "not_checked", "google_grant": "not_checked",
              "grant_counts": {}, "grant_list_complete": False, "folder_read": "not_checked",
              "send": "not_tested", "message_read": "not_tested",
              "ready_for_crm": False, "requests": 0}
    deadline = datetime.now(timezone.utc) + timedelta(seconds=18)

    async def get(r, *segments, query=()):
        report["requests"] += 1
        return await _metadata(r, key, transport_factory, segments, query, deadline)

    candidates = ("us", "eu") if region == "auto" else (region,)
    for candidate in candidates:
        try:
            application = (await get(candidate, "v3", "applications")).get("data")
            if (type(application) is not dict or not _uuid(application.get("application_id"))
                    or application.get("region") != candidate
                    or application.get("environment") not in ("production", "staging")):
                raise HealthUnavailable()
        except ExchangeStatus as error:
            report["key"] = _status(error)
            if error.status == 401 and candidate != candidates[-1]:
                continue
            return report
        except (ExchangeUnavailable, HealthUnavailable) as error:
            report["key"] = _status(error)
            return report
        report["key"] = "verified"
        report["region"] = candidate
        report["application_environment"] = application["environment"]
        callbacks = application.get("callback_uris")
        report["callback_count"] = len(callbacks) if type(callbacks) is list else None
        break

    try:
        connectors = _rows(await get(candidate, "v3", "connectors",
                                     query=(("limit", str(LIMIT)),)), LIMIT)
        report["connector_counts"] = _provider_counts(connectors)
        report["connectors"] = "verified" if len(connectors) < LIMIT else "partial"
    except (ExchangeUnavailable, HealthUnavailable) as error:
        report["connectors"] = _status(error)

    try:
        data = await get(candidate, "v3", "grants", query=(("limit", str(LIMIT)),))
        rows = _rows(data, LIMIT)
        ids = [row.get("id") for row in rows]
        if not all(_uuid(value) for value in ids) or len(set(ids)) != len(ids):
            raise HealthUnavailable()
    except (ExchangeUnavailable, HealthUnavailable) as error:
        report["grant_inventory"] = _status(error)
        return report
    report["grant_counts"] = _provider_counts(rows)
    complete = len(rows) < LIMIT and data.get("next_cursor") is None
    report["grant_list_complete"] = complete
    report["grant_inventory"] = "verified" if complete else "partial"

    google = [row for row in rows if row.get("provider") == "google"]
    if not complete:
        report["google_grant"] = "partial_inventory"
        return report
    if selected_google_grant is not None:
        google = [row for row in google if row.get("id") == selected_google_grant]
    if not google:
        report["google_grant"] = "not_connected"
        return report
    if len(google) != 1:
        report["google_grant"] = "select_grant"
        return report
    grant = google[0]
    grant_id = grant.get("id")
    if not _uuid(grant_id):
        report["google_grant"] = "invalid_response"
        return report
    try:
        detail = (await get(candidate, "v3", "grants", grant_id)).get("data")
    except ExchangeUnavailable as error:
        report["google_grant"] = _status(error)
        return report
    if (type(detail) is not dict or detail.get("id") != grant_id or detail.get("provider") != "google"
            or ("blocked" in detail and type(detail["blocked"]) is not bool)):
        report["google_grant"] = "invalid_response"
        return report
    if detail.get("blocked") is True:
        report["google_grant"] = "blocked"
        return report
    if detail.get("grant_status") != "valid":
        report["google_grant"] = ("reauthenticate" if detail.get("grant_status") == "invalid"
                                  else "unknown_status")
        return report
    report["google_grant"] = "valid"
    try:
        folders = _rows(await get(candidate, "v3", "grants", grant_id, "folders",
                                  query=(("limit", "1"),)), 1)
        if not folders or any(row.get("grant_id") != grant_id or row.get("object") != "folder"
                              for row in folders):
            report["folder_read"] = "incomplete"
        else:
            report["folder_read"] = "verified"
    except (ExchangeUnavailable, HealthUnavailable) as error:
        report["folder_read"] = _status(error)
    # Metadata/readiness is not authorization to send or enroll this grant.
    return report


def main():
    parser = argparse.ArgumentParser(description="Read-only Nylas application health")
    parser.add_argument("--key-file", required=True)
    parser.add_argument("--region", choices=("us", "eu", "auto"), required=True)
    args = parser.parse_args()
    # Do not enable verbose provider, URL, HTTP request or secret logging.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).disabled = True
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
    try:
        key = read_key_file(args.key_file)
        result = asyncio.run(diagnose(key=key, region=args.region,
            transport_factory=lambda: httpx.AsyncHTTPTransport(
                verify=True, trust_env=False, retries=0)))
    except Exception:
        print(json.dumps({"schema": "crm.nylas.health.v1", "key": "unavailable",
                          "send": "not_tested", "ready_for_crm": False}))
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["key"] == "verified" else 2


if __name__ == "__main__":
    raise SystemExit(main())
