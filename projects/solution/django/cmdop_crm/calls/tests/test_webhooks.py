"""Calls: LiveKit's signed webhook through the real route, the call and track state, and per-track audio egress.
LiveKit itself is a fake with the client's methods; every request is signed the way LiveKit signs."""
import base64
import hashlib
import json
import time
from datetime import timedelta
from unittest import mock
from uuid import uuid4

import jwt
from django.test import TestCase, override_settings
from django.utils import timezone

from cmdop_crm.calls import erasure, livekit, webhooks
from cmdop_crm.calls.models import Call, CallTrack, Seat, WebhookEvent
from cmdop_crm.calls.tests.test_calls import KEY, SECRET, CallsFixture

ROUTE = "/apix/crm/calls/webhook/livekit/"
SPOOL = "/data/calls-spool"


class FakeLiveKit:
    def __init__(self):
        self.live, self.running, self.started, self.down = set(), [], [], False

    def _check(self):
        if self.down:
            raise livekit.LiveKitUnavailable("down")

    def list_rooms(self, names):
        self._check()
        return [{"name": n, "sid": "RM_1"} for n in names if n in self.live]

    def room_is_live(self, name):
        self._check()
        return name in self.live

    def list_egress(self, room):
        self._check()
        return [r for r in self.running if r["roomName"] == room]

    def start_track_egress(self, room, track_id, filepath):
        self._check()
        info = {"egressId": f"EG_{len(self.started) + 1}", "roomName": room, "track": {"trackId": track_id}}
        self.started.append((room, track_id, filepath))
        self.running.append(info)
        return info


@override_settings(ROOT_URLCONF="cmdop_crm.calls.urls")
class WebhookTests(CallsFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.configure(egress_path=SPOOL)
        self.lk = FakeLiveKit()
        patcher = mock.patch.object(livekit, "client", return_value=self.lk)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.call_room = self.room(title="Intro")
        self.host = Seat.objects.create(room=self.call_room, role=Seat.Role.HOST, user=self.staff)
        self.guest = Seat.objects.create(room=self.call_room, role=Seat.Role.GUEST, guest_name="Guest")

    def post(self, event, *, secret=SECRET, key=KEY, body=None, header=None):
        body = body if body is not None else json.dumps(event).encode()
        digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
        token = jwt.encode({"iss": key, "exp": int(time.time()) + 300, "sha256": digest}, secret, algorithm="HS256")
        return self.client.post(ROUTE, data=body, content_type="application/webhook+json", HTTP_HOST="localhost",
                                HTTP_AUTHORIZATION=token if header is None else header)

    def event(self, name, **fields):
        return {"id": "EV_" + uuid4().hex[:12], "event": name, "createdAt": str(int(time.time())),
                "room": {"name": self.call_room.media_name, "sid": "RM_1"}, **fields}

    def publish(self, seat, track="TR_a1", kind="AUDIO", source="MICROPHONE"):
        return self.post(self.event("track_published", participant={"identity": seat.identity},
                                    track={"sid": track, "type": kind, "source": source}))

    def ended(self, egress_id, status="EGRESS_COMPLETE", path=None, track="TR_a1"):
        info = {"egressId": egress_id, "roomName": self.call_room.media_name, "status": status, "track": {"trackId": track},
                "fileResults": [{"filename": path or f"{SPOOL}/{self.call_room.media_name}/x/{track}-1.ogg", "size": "2048"}]}
        return self.post({**self.event("egress_ended"), "egressInfo": info})

    # --- the door

    def test_only_a_request_signed_by_this_stack_over_this_body_is_applied(self):
        self.lk.live.add(self.call_room.media_name)
        event = self.event("room_started")
        self.assertEqual(self.post(event, secret="x" * 48).status_code, 401)
        self.assertEqual(self.post(event, key="APIother").status_code, 401)
        self.assertEqual(self.post(event, header="").status_code, 401)
        signed_for_other = json.dumps({**event, "id": "EV_other"}).encode()
        digest = base64.b64encode(hashlib.sha256(signed_for_other).digest()).decode()
        token = jwt.encode({"iss": KEY, "exp": int(time.time()) + 300, "sha256": digest}, SECRET, algorithm="HS256")
        self.assertEqual(self.post(event, header=token).status_code, 401)
        self.assertFalse(Call.objects.exists())
        answer = self.post(event)
        self.assertEqual((answer.status_code, answer.json()), (200, {"outcome": "applied"}))
        self.assertEqual(Call.objects.get().state, Call.State.LIVE)

    def test_a_replay_an_old_event_and_a_switched_off_deployment(self):
        self.lk.live.add(self.call_room.media_name)
        event = self.event("room_started")
        self.assertEqual(self.post(event).json(), {"outcome": "applied"})
        self.assertEqual(self.post(event).json(), {"outcome": "replay"})
        self.assertEqual(Call.objects.count(), 1)
        stale = {**self.event("room_started"), "createdAt": str(int(time.time()) - 3600)}
        self.assertEqual(self.post(stale).status_code, 400)
        self.assertEqual(self.post({**self.event("room_started"), "id": ""}).status_code, 400)
        self.assertEqual(self.post(None, body=b"[1]").status_code, 400)
        self.configure(enabled=False)
        self.assertEqual(self.post(self.event("room_started")).status_code, 503)

    def test_the_route_is_outside_every_tenant_and_staff_route(self):
        self.assertEqual(self.client.get(ROUTE, HTTP_HOST="localhost").status_code, 405)
        self.assertEqual(self.post(None, body=b"x" * (70 * 1024)).status_code, 413)

    # --- calls

    def test_a_call_opens_only_while_livekit_says_the_room_runs_and_ends_once(self):
        self.assertEqual(self.post(self.event("room_started")).json(), {"outcome": "stale"})
        self.assertFalse(Call.objects.exists())
        self.lk.live.add(self.call_room.media_name)
        self.post(self.event("room_started"))
        self.post(self.event("room_started"))
        call = Call.objects.get()
        self.assertEqual((call.livekit_room_sid, call.state), ("RM_1", "live"))
        # A finish while LiveKit still runs the room belongs to an older run.
        self.assertEqual(self.post(self.event("room_finished")).json(), {"outcome": "stale"})
        self.lk.live.clear()
        self.assertEqual(self.post(self.event("room_finished")).json(), {"outcome": "applied"})
        call.refresh_from_db()
        self.assertEqual(call.state, "ended")
        self.assertIsNotNone(call.ended_at)
        self.assertEqual(self.post(self.event("room_finished")).json(), {"outcome": "stale"})

    def test_an_event_of_another_room_or_kind_is_ignored(self):
        other = self.event("room_started")
        other["room"] = {"name": "not-ours"}
        self.assertEqual(self.post(other).json(), {"outcome": "ignored"})
        self.assertEqual(self.post(self.event("participant_joined")).json(), {"outcome": "ignored"})

    # --- tracks and egress

    def test_each_audio_track_of_a_recorded_room_is_captured_once_into_the_spool(self):
        self.lk.live.add(self.call_room.media_name)
        self.assertEqual(self.publish(self.guest).json(), {"outcome": "applied"})
        self.publish(self.guest)  # the same track again (another event id): no second egress
        self.assertEqual(len(self.lk.started), 1)
        room, track, path = self.lk.started[0]
        call = Call.objects.get()
        self.assertEqual((room, track), (self.call_room.media_name, "TR_a1"))
        self.assertEqual(path, f"{SPOOL}/{self.call_room.media_name}/{call.pk}/TR_a1-{{time}}")
        row = CallTrack.objects.get()
        self.assertEqual((row.seat, row.kind, row.egress_id, row.file_state), (self.guest, "audio", "EG_1", "pending"))
        # A track LiveKit already records (another starter won) is taken over, not started twice.
        self.lk.running.append({"egressId": "EG_9", "roomName": self.call_room.media_name, "track": {"trackId": "TR_b2"}})
        self.publish(self.host, track="TR_b2")
        self.assertEqual(len(self.lk.started), 1)
        self.assertEqual(CallTrack.objects.get(livekit_track_id="TR_b2").egress_id, "EG_9")

    def test_video_an_unrecorded_room_no_spool_and_strangers_record_nothing(self):
        self.lk.live.add(self.call_room.media_name)
        self.publish(self.guest, track="TR_v", kind="VIDEO", source="CAMERA")
        self.assertEqual(CallTrack.objects.get(livekit_track_id="TR_v").file_state, "none")
        self.assertEqual(self.post(self.event("track_published", participant={"identity": "EG_recorder"},
                                              track={"sid": "TR_x", "type": "AUDIO"})).json(), {"outcome": "ignored"})
        self.configure(egress_path=None)
        self.publish(self.guest, track="TR_n")
        self.assertEqual(CallTrack.objects.get(livekit_track_id="TR_n").file_state, "none")
        self.configure(egress_path="../etc")
        self.publish(self.guest, track="TR_r")
        self.assertEqual(CallTrack.objects.get(livekit_track_id="TR_r").file_state, "none")
        self.assertEqual(self.lk.started, [])

    def test_livekit_down_leaves_nothing_and_the_redelivery_applies(self):
        self.lk.live.add(self.call_room.media_name)
        self.lk.down = True
        event = self.event("track_published", participant={"identity": self.guest.identity},
                           track={"sid": "TR_a1", "type": "AUDIO"})
        self.assertEqual(self.post(event).status_code, 503)
        self.assertFalse(Call.objects.exists() or CallTrack.objects.exists() or WebhookEvent.objects.exists())
        self.lk.down = False
        self.assertEqual(self.post(event).json(), {"outcome": "applied"})
        self.assertEqual(CallTrack.objects.get().egress_id, "EG_1")

    def test_egress_end_stores_the_file_once_and_failures_are_kept_by_their_status_word(self):
        self.lk.live.add(self.call_room.media_name)
        self.publish(self.guest)
        self.publish(self.host, track="TR_b2")
        self.assertEqual(self.ended("EG_1").json(), {"outcome": "applied"})
        row = CallTrack.objects.get(livekit_track_id="TR_a1")
        self.assertEqual((row.file_state, row.file_size), ("stored", 2048))
        self.assertTrue(row.file_path.startswith(f"{SPOOL}/{self.call_room.media_name}/"))
        self.assertEqual(self.ended("EG_1", status="EGRESS_FAILED").json(), {"outcome": "stale"})
        self.assertEqual(self.ended("EG_2", status="EGRESS_ACTIVE", track="TR_b2").json(), {"outcome": "stale"})
        self.assertEqual(self.ended("EG_2", status="EGRESS_LIMIT_REACHED", track="TR_b2").json(), {"outcome": "applied"})
        failed = CallTrack.objects.get(livekit_track_id="TR_b2")
        self.assertEqual((failed.file_state, failed.file_path, failed.error), ("failed", "", "EGRESS_LIMIT_REACHED"))
        self.assertEqual(Call.objects.get().error, "EGRESS_LIMIT_REACHED")

    def test_a_file_reported_outside_the_spool_is_refused(self):
        self.lk.live.add(self.call_room.media_name)
        self.publish(self.guest)
        self.ended("EG_1", path="/etc/passwd")
        row = CallTrack.objects.get()
        self.assertEqual((row.file_state, row.file_path, row.error), ("failed", "", "EGRESS_OUTSIDE_SPOOL"))
        self.publish(self.guest, track="TR_c3")
        self.ended("EG_2", path=f"{SPOOL}/../etc/x", track="TR_c3")
        self.assertEqual(CallTrack.objects.get(livekit_track_id="TR_c3").file_state, "failed")

    def test_egress_started_fills_a_missing_id_and_retention_takes_a_guest_recordings(self):
        self.lk.live.add(self.call_room.media_name)
        self.configure(egress_path=None)
        self.publish(self.guest, track="TR_s")
        CallTrack.objects.filter(livekit_track_id="TR_s").update(file_state="pending")
        info = {"egressId": "EG_7", "roomName": self.call_room.media_name, "track": {"trackId": "TR_s"}}
        self.assertEqual(self.post({**self.event("egress_started"), "egressInfo": info}).json(), {"outcome": "applied"})
        self.assertEqual(CallTrack.objects.get().egress_id, "EG_7")
        Seat.objects.filter(pk=self.guest.pk).update(created_at=timezone.now() - timedelta(days=91))
        self.assertEqual(erasure.sweep_guests(), 1)
        self.assertFalse(CallTrack.objects.exists())
        self.assertTrue(Call.objects.exists())
        WebhookEvent.objects.update(received_at=timezone.now() - timedelta(days=3))
        held = WebhookEvent.objects.count()
        self.assertEqual((held, webhooks.sweep_events()), (2, 2))
        self.assertFalse(WebhookEvent.objects.exists())
