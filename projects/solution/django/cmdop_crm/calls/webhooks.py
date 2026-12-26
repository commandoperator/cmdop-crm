"""LiveKit webhook events become call state.

Webhooks are neither ordered nor exactly-once, so:
- an event id is applied once (`WebhookEvent`); the row is written in the same transaction as the change, so a failed
  attempt leaves nothing behind and LiveKit's next delivery applies it;
- an event that would open or close a call asks LiveKit first, because the payload may describe a state already gone;
- every write is conditional, so the same change arriving through two events is a no-op the second time;
- `egress_ended` is terminal by definition: its payload is applied once per track.
When LiveKit cannot be asked, `LiveKitUnavailable` propagates: the route answers 503 and LiveKit delivers again.

The audio of a recorded room is captured per published audio track into the spool (`egress_path`); video is listed
and never recorded (audio only). Nothing here reads a name, an address or a word of the call.
"""
from __future__ import annotations

import time
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import conf
from . import livekit as lk
from .models import Call, CallTrack, Room, Seat, WebhookEvent

ALIAS = "default"
APPLIED, IGNORED, STALE, REPLAY = "applied", "ignored", "stale", "replay"
SKEW_S = 600
_FAILED = {"EGRESS_FAILED", "EGRESS_ABORTED", "EGRESS_LIMIT_REACHED"}


class BadEvent(ValueError):
    """Signed but unusable: no id, too old or from the future, or not an object."""


def handle(event: Any, *, client=None, now: float | None = None) -> str:
    """Apply one verified event. Returns applied, ignored (not ours), stale (LiveKit says it no longer holds) or
    replay (this event id was applied before)."""
    if not isinstance(event, dict):
        raise BadEvent("not an event")
    event_id, name = event.get("id"), event.get("event")
    if type(event_id) is not str or not 1 <= len(event_id) <= 64 or type(name) is not str:
        raise BadEvent("no event id")
    try:
        created = int(event.get("createdAt"))
    except (TypeError, ValueError):
        raise BadEvent("no event time") from None
    if abs((time.time() if now is None else now) - created) > SKEW_S:
        raise BadEvent("event time out of range")
    with transaction.atomic(using=ALIAS):
        if WebhookEvent.objects.using(ALIAS).filter(pk=event_id).exists():
            return REPLAY
        handler = _HANDLERS.get(name)
        room = _room_of(event) if handler else None
        outcome = handler(room, event, client) if room is not None else IGNORED
        try:
            with transaction.atomic(using=ALIAS):
                WebhookEvent.objects.using(ALIAS).create(event_id=event_id, name=name[:32], outcome=outcome)
        except IntegrityError:
            # A parallel delivery of the same id got there first; this one's writes were conditional no-ops.
            return REPLAY
        return outcome


def _room_of(event: dict) -> Room | None:
    name = (event.get("room") or {}).get("name") or (event.get("egressInfo") or {}).get("roomName") or ""
    pk = Room.pk_of(name)
    return Room.objects.using(ALIAS).filter(pk=pk).first() if pk else None


def _client(client):
    return client or lk.client()


def _open_call(room: Room, sid: str) -> Call:
    call = Call.objects.using(ALIAS).filter(room=room, state=Call.State.LIVE).first()
    if call is None:
        try:
            with transaction.atomic(using=ALIAS):
                call = Call.objects.using(ALIAS).create(room=room, livekit_room_sid=sid)
        except IntegrityError:  # another event opened it a moment ago
            call = Call.objects.using(ALIAS).get(room=room, state=Call.State.LIVE)
    if sid and not call.livekit_room_sid:
        Call.objects.using(ALIAS).filter(pk=call.pk, livekit_room_sid="").update(livekit_room_sid=sid)
        call.livekit_room_sid = sid
    return call


def _live_call(room: Room, event: dict, client) -> Call | None:
    """The live call; a new one only if LiveKit says the room runs now (a late event must not open a ghost call)."""
    live = Call.objects.using(ALIAS).filter(room=room, state=Call.State.LIVE).first()
    if live is not None:
        return live
    expected = (event.get("room") or {}).get("sid") or ""
    for actual in _client(client).list_rooms([room.media_name]):
        if actual.get("name") == room.media_name and not (expected and actual.get("sid") and actual["sid"] != expected):
            return _open_call(room, actual.get("sid") or expected)
    return None


def _on_room_started(room, event, client):
    return APPLIED if _live_call(room, event, client) else STALE


def _on_room_finished(room, event, client):
    if _client(client).room_is_live(room.media_name):
        return STALE  # a later run of the room is live; this finish belongs to an older one
    ended = Call.objects.using(ALIAS).filter(room=room, state=Call.State.LIVE).update(
        state=Call.State.ENDED, ended_at=timezone.now())
    # Tracks still waiting for a file keep waiting: their `egress_ended` arrives after the room's end.
    return APPLIED if ended else STALE


def published_kind(kind, source) -> str:
    """LiveKit's TrackInfo, including microphone events that omit the zero-valued AUDIO enum."""
    kind, source = str(kind).lower(), str(source).lower()
    if kind in ("1", "video") or source in ("1", "3", "camera", "screen_share"):
        return "video"
    if kind in ("0", "audio") or (kind == "" and source in ("2", "4", "microphone", "screen_share_audio")):
        return "audio"
    return "unknown"


def _on_track_published(room, event, client):
    track = event.get("track") or {}
    track_id = track.get("sid") or ""
    if type(track_id) is not str or not track_id or len(track_id) > 64:
        return IGNORED
    call = _live_call(room, event, client)
    if call is None:
        return STALE
    sid = (event.get("room") or {}).get("sid") or ""
    if sid and call.livekit_room_sid and sid != call.livekit_room_sid:
        return STALE
    identity = str((event.get("participant") or {}).get("identity") or "")[:40]
    seat = Seat.objects.using(ALIAS).filter(room=room, identity=identity).first() if identity else None
    if seat is None:
        return IGNORED  # egress, an agent, or a seat that no longer exists
    kind = published_kind(track.get("type", ""), track.get("source", ""))
    row, created = CallTrack.objects.using(ALIAS).get_or_create(
        call=call, livekit_track_id=track_id,
        defaults={"seat": seat, "identity": identity, "kind": kind, "source": str(track.get("source", ""))[:24].lower()})
    if created and not (kind == "audio" and room.recorded and conf.current().recording):
        CallTrack.objects.using(ALIAS).filter(pk=row.pk).update(file_state=CallTrack.File.NONE)
        return APPLIED
    if row.file_state == CallTrack.File.PENDING and not row.egress_id:
        _capture(room, call, row, client)
    return APPLIED


def _capture(room: Room, call: Call, row: CallTrack, client) -> None:
    """Start the track's egress unless LiveKit already runs one for it. Locked per track: one starter."""
    locked = CallTrack.objects.using(ALIAS).select_for_update(skip_locked=True).filter(
        pk=row.pk, egress_id="", file_state=CallTrack.File.PENDING).first()
    if locked is None:
        return
    lkc = _client(client)
    running = next((info for info in lkc.list_egress(room.media_name) if _track_of(info) == row.livekit_track_id), None)
    if running is None:
        spool = conf.current().egress_path
        running = lkc.start_track_egress(room.media_name, row.livekit_track_id,
                                         f"{spool}/{room.media_name}/{call.pk}/{row.livekit_track_id}-{{time}}")
    egress_id = running.get("egressId") or running.get("egress_id") or ""
    if type(egress_id) is not str or not egress_id:
        raise lk.LiveKitUnavailable("egress start gave no id")
    CallTrack.objects.using(ALIAS).filter(pk=row.pk, egress_id="").update(egress_id=egress_id[:64])


def _track_of(info: Any) -> str:
    """The track id anywhere in an egress info (protobuf JSON nests it under the request kind)."""
    if isinstance(info, dict):
        for key in ("trackId", "track_id"):
            if isinstance(info.get(key), str) and info[key]:
                return info[key]
        values = info.values()
    elif isinstance(info, list):
        values = info
    else:
        return ""
    for value in values:
        found = _track_of(value)
        if found:
            return found
    return ""


def _on_egress_started(room, event, client):
    info = event.get("egressInfo") or {}
    egress_id, track_id = info.get("egressId") or "", _track_of(info)
    if not (type(egress_id) is str and egress_id and track_id):
        return IGNORED
    updated = CallTrack.objects.using(ALIAS).filter(call__room=room, livekit_track_id=track_id, egress_id="").update(
        egress_id=egress_id[:64])
    return APPLIED if updated else STALE


def _on_egress_ended(room, event, client):
    info = event.get("egressInfo") or {}
    egress_id, status = info.get("egressId") or "", info.get("status") or ""
    if type(egress_id) is not str or not egress_id:
        return IGNORED
    failed = status in _FAILED
    if status != "EGRESS_COMPLETE" and not failed:
        return STALE  # not terminal yet
    files = info.get("fileResults") or ([info["file"]] if isinstance(info.get("file"), dict) else [])
    first = files[0] if files and isinstance(files[0], dict) else {}
    path = str(first.get("filename") or first.get("location") or "")
    spool = conf.current().egress_path
    if path and not (spool and path.startswith(spool + "/") and ".." not in path):
        path, failed, status = "", True, "EGRESS_OUTSIDE_SPOOL"  # never trust a path outside our own spool
    try:
        size = max(0, int(first.get("size") or 0))
    except (TypeError, ValueError):
        size = 0
    tracks = CallTrack.objects.using(ALIAS).select_for_update().filter(call__room=room)
    track_id = _track_of(info)
    row = tracks.filter(egress_id=egress_id).first() or (tracks.filter(livekit_track_id=track_id).first()
                                                          if track_id else None)
    if row is None:
        return STALE
    if row.file_state != CallTrack.File.PENDING:
        return STALE  # already settled by an earlier delivery
    row.egress_id = egress_id[:64]
    row.file_state = CallTrack.File.FAILED if failed else CallTrack.File.STORED
    row.file_path = "" if failed else path[:300]
    row.file_size = None if failed else (size or None)
    row.error = status[:64] if failed else ""
    row.save(update_fields=["egress_id", "file_state", "file_path", "file_size", "error"])
    if failed:
        Call.objects.using(ALIAS).filter(pk=row.call_id, error="").update(error=status[:64])
    return APPLIED


_HANDLERS = {
    "room_started": _on_room_started,
    "room_finished": _on_room_finished,
    "track_published": _on_track_published,
    "egress_started": _on_egress_started,
    "egress_ended": _on_egress_ended,
}


def sweep_events(*, now=None, keep_days: int = 2) -> int:
    """Forget event ids older than any redelivery (the time check refuses them anyway). Returns how many went."""
    from datetime import timedelta
    cutoff = (now or timezone.now()) - timedelta(days=keep_days)
    return WebhookEvent.objects.using(ALIAS).filter(received_at__lt=cutoff).delete()[0]
