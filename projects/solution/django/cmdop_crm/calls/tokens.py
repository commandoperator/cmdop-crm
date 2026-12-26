"""LiveKit access tokens, minted with PyJWT (HS256 with this deployment's LiveKit secret). A guest
publishes audio and video, no data.

The identity always comes from a `Seat` row, never from the request."""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

import jwt

from .conf import CallsSettings


class NotConfigured(RuntimeError):
    pass


def role_grants(role: str) -> dict[str, bool]:
    if role == "host":
        return {"canPublish": True, "canSubscribe": True, "canPublishData": True, "roomAdmin": True}
    if role == "guest":
        return {"canPublish": True, "canSubscribe": True, "canPublishData": False}
    raise ValueError(f"unknown role: {role!r}")


def mint_join_token(cfg: CallsSettings, *, room: str, identity: str, role: str, name: str, now: int | None = None) -> str:
    if not cfg.available:
        raise NotConfigured("calls are off in this deployment")
    issued = int(time.time()) if now is None else now
    claims = {"iss": cfg.api_key, "sub": identity, "nbf": issued, "exp": issued + cfg.token_ttl_minutes * 60,
              "name": name, "video": {"room": room, "roomJoin": True, **role_grants(role)}}
    return jwt.encode(claims, cfg.api_secret, algorithm="HS256")


def mint_service_token(cfg: CallsSettings, *, ttl_s: int = 60, room: str | None = None, **grants: bool) -> str:
    """A short server-to-server token for LiveKit's Twirp API (`roomList`, `roomAdmin`, `roomRecord`)."""
    if not cfg.available:
        raise NotConfigured("calls are off in this deployment")
    video = dict(grants)
    if room:
        video["room"] = room
    issued = int(time.time())
    return jwt.encode({"iss": cfg.api_key, "sub": "crm-django", "nbf": issued, "exp": issued + ttl_s, "video": video},
                      cfg.api_secret, algorithm="HS256")


def verify_webhook(cfg: CallsSettings, header: str, body: bytes) -> None:
    """LiveKit signs each webhook: a JWT under this stack's secret, issued by its key, whose `sha256` claim is the
    base64 SHA-256 of the raw body. Raises `jwt.PyJWTError` on any mismatch; compares the digest in constant time."""
    if not cfg.available:
        raise NotConfigured("calls are off in this deployment")
    token = header.removeprefix("Bearer ").strip()  # LiveKit sends the bare token
    if not token:
        raise jwt.InvalidTokenError("no token")
    claims = jwt.decode(token, cfg.api_secret, algorithms=["HS256"],
                        options={"require": ["exp", "iss", "sha256"]}, issuer=cfg.api_key, leeway=5)
    digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
    if not hmac.compare_digest(str(claims["sha256"]), digest):
        raise jwt.InvalidTokenError("body digest mismatch")
