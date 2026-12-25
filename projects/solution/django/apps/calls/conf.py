"""Calls settings of this deployment: typed, read once per call, secrets as files.

Non-secret values come from `settings.CRM_CALLS` (a dict the deployment's settings set); secrets are files in
`secrets_dir` (`/run/secrets` by default): `calls_livekit_key`, `calls_livekit_secret`, `calls_turnstile_secret`,
`openrouter_api_key`. Calls are available only when the deployment's flag is on , every URL is
set and both LiveKit secrets are present; anything missing keeps the section off. No value is ever logged.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings

SECRET_FILES = ("calls_livekit_key", "calls_livekit_secret", "calls_turnstile_secret", "openrouter_api_key")


def _url(value, schemes):
    if type(value) is not str or not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in schemes or not parts.hostname or parts.query or parts.fragment or parts.username:
        return None
    return value.rstrip("/")


def _secret(directory: Path, name: str, minimum: int) -> str | None:
    try:
        value = (directory / name).read_text().strip()
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return None
    return value if len(value) >= minimum else None


def _path(value) -> str | None:
    """An absolute directory with plain segments only: egress writes there, and Django later reads it back."""
    if type(value) is not str or not value.startswith("/") or len(value) > 200:
        return None
    parts = value.strip("/").split("/")
    if not all(part and part not in (".", "..") and all(c.isalnum() or c in "-_." for c in part) for part in parts):
        return None
    return "/" + "/".join(parts)


def _int(raw: dict, key: str, default: int, low: int, high: int) -> int:
    value = raw.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"CRM_CALLS[{key!r}] must be an integer {low}..{high}")
    return value


@dataclass(frozen=True)
class CallsSettings:
    enabled: bool
    livekit_url: str | None       # wss:// the browsers connect to (rtc.<domain>)
    api_url: str | None           # http(s):// Django calls LiveKit's Twirp API on (internal network)
    meet_url: str | None          # https:// the guest join page (meet.<domain>)
    api_key: str | None
    api_secret: str | None
    turnstile_secret: str | None
    openrouter_key_present: bool
    token_ttl_minutes: int        # good for joining only: the media server renews it for whoever is connected
    personal_link_days: int
    guest_cap: int
    lookup_limit: int
    lookup_window_s: int
    room_join_limit: int
    audio_retention_days: int     # 0 = keep audio
    guest_retention_days: int
    egress_path: str | None = None  # The spool, the same absolute path in the egress and Django containers

    @property
    def available(self) -> bool:
        return bool(self.enabled and self.livekit_url and self.api_url and self.meet_url
                    and self.api_key and self.api_secret)

    @property
    def recording(self) -> bool:
        """Audio egress is asked for only with a spool configured; without it a call runs and keeps no audio."""
        return self.available and self.egress_path is not None

    @property
    def general_links(self) -> bool:
        """A general link admits strangers only behind a challenge."""
        return self.available and self.turnstile_secret is not None

    def __repr__(self):  # never print a secret
        return f"CallsSettings(available={self.available}, general_links={self.general_links})"


def current() -> CallsSettings:
    raw = getattr(settings, "CRM_CALLS", None) or {}
    if not isinstance(raw, dict):
        raise ValueError("CRM_CALLS must be a dict")
    directory = Path(raw.get("secrets_dir", "/run/secrets"))
    return CallsSettings(
        enabled=raw.get("enabled") is True,
        livekit_url=_url(raw.get("livekit_url"), {"wss"}),
        api_url=_url(raw.get("api_url"), {"http", "https"}),
        meet_url=_url(raw.get("meet_url"), {"https"}),
        api_key=_secret(directory, "calls_livekit_key", 8),
        api_secret=_secret(directory, "calls_livekit_secret", 32),
        turnstile_secret=_secret(directory, "calls_turnstile_secret", 16),
        openrouter_key_present=_secret(directory, "openrouter_api_key", 16) is not None,
        token_ttl_minutes=_int(raw, "token_ttl_minutes", 10, 5, 24 * 60),
        personal_link_days=_int(raw, "personal_link_days", 7, 1, 30),
        guest_cap=_int(raw, "guest_cap", 8, 1, 50),
        lookup_limit=_int(raw, "lookup_limit", 20, 1, 1000),
        lookup_window_s=_int(raw, "lookup_window_s", 600, 60, 86400),
        room_join_limit=_int(raw, "room_join_limit", 30, 1, 1000),
        audio_retention_days=_int(raw, "audio_retention_days", 0, 0, 36500),
        guest_retention_days=_int(raw, "guest_retention_days", 90, 1, 3650),
        egress_path=_path(raw.get("egress_path")),
    )
