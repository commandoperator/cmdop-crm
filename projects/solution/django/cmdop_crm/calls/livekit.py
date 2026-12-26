"""LiveKit's server API over Twirp (POST JSON to `<api_url>/twirp/livekit.<Service>/<Method>`): the only place Django
talks to LiveKit. Reduced to what the webhook reads and
starts. Tests replace `client()` with a fake of the same methods; nothing else in `calls` opens a connection.
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from . import conf
from .tokens import NotConfigured, mint_service_token

log = logging.getLogger(__name__)
TIMEOUT_S = 5.0


class LiveKitUnavailable(RuntimeError):
    """LiveKit did not answer, or answered with an error: the webhook says 503 and LiveKit delivers again."""


class Client:
    def __init__(self, cfg: conf.CallsSettings):
        self.cfg = cfg

    def _call(self, service: str, method: str, body: dict[str, Any], *, room: str | None = None,
              **grants: bool) -> dict[str, Any]:
        token = mint_service_token(self.cfg, room=room, **grants)
        try:
            response = httpx.post(f"{self.cfg.api_url}/twirp/livekit.{service}/{method}", json=body,
                                  headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT_S)
            response.raise_for_status()
            answer = response.json()
        except (httpx.HTTPError, ValueError) as err:
            # The body may echo the request: log the status only.
            status = getattr(getattr(err, "response", None), "status_code", None)
            log.warning("calls livekit %s/%s failed: %s status=%s", service, method, type(err).__name__, status)
            raise LiveKitUnavailable(f"{service}/{method}") from None
        if not isinstance(answer, dict):
            raise LiveKitUnavailable(f"{service}/{method}")
        return answer

    def list_rooms(self, names: list[str]) -> list[dict[str, Any]]:
        return self._call("RoomService", "ListRooms", {"names": names}, roomList=True).get("rooms") or []

    def list_egress(self, room: str) -> list[dict[str, Any]]:
        return self._call("Egress", "ListEgress", {"roomName": room, "active": True}, roomRecord=True).get("items") or []

    def start_track_egress(self, room: str, track_id: str, filepath: str) -> dict[str, Any]:
        """Record one published track into one file on the spool."""
        return self._call("Egress", "StartTrackEgress",
                          {"roomName": room, "trackId": track_id, "file": {"filepath": filepath}}, roomRecord=True)

    def delete_room(self, name: str) -> None:
        """End the call for everyone in it. A room that is not there has ended already."""
        try:
            self._call("RoomService", "DeleteRoom", {"room": name}, roomCreate=True)
        except LiveKitUnavailable:
            if self.list_rooms([name]):
                raise

    def room_is_live(self, name: str) -> bool:
        return any(r.get("name") == name for r in self.list_rooms([name]))


def client() -> Client:
    cfg = conf.current()
    if not cfg.available:
        raise NotConfigured("calls are off in this deployment")
    return Client(cfg)
