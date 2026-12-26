"""Calls: settings, tokens, rooms, seats and the join rules, through the services and the real routes."""
import json
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import SkipTest, mock
from uuid import uuid4

import jwt
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not (apps.is_installed("cmdop_crm.calls") and apps.is_installed("cmdop_crm.crm.apps.contacts")):
    raise SkipTest("Calls need the calls and directory apps.")

from cmdop_crm.access.models import ProjectAccess, Project
from cmdop_crm.access.services import AccessUnavailable, provision_organization
from cmdop_crm.calls import conf, livekit, services
from cmdop_crm.calls.models import Room, Seat
from cmdop_crm.calls.tokens import mint_join_token
from cmdop_crm.crm.apps.contacts.services import create_record

KEY, SECRET = "APIcallstest", "s" * 48


class CallsSettingsMixin:
    def setUp(self):
        super().setUp()
        cache.clear()
        self.secrets = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.secrets)
        (self.secrets / "calls_livekit_key").write_text(KEY)
        (self.secrets / "calls_livekit_secret").write_text(SECRET + "\n")
        self.calls = {"enabled": True, "livekit_url": "wss://crm-rtc.example.invalid",
                      "api_url": "http://crm-livekit:7880", "meet_url": "https://meet.example.invalid",
                      "secrets_dir": str(self.secrets)}
        patcher = override_settings(CRM_CALLS=self.calls)
        patcher.enable()
        self.addCleanup(patcher.disable)

    def configure(self, **changes):
        patcher = override_settings(CRM_CALLS={**self.calls, **changes})
        patcher.enable()
        self.addCleanup(patcher.disable)

    def turnstile(self):
        (self.secrets / "calls_turnstile_secret").write_text("t" * 32)


class SettingsTests(CallsSettingsMixin, SimpleTestCase):
    def test_available_only_with_the_flag_every_url_and_both_secrets(self):
        self.assertTrue(conf.current().available)
        self.assertFalse(conf.current().general_links)
        for change in ({"enabled": False}, {"enabled": "yes"}, {"livekit_url": "ws://x.invalid"},
                       {"meet_url": "http://meet.invalid"}, {"api_url": None}, {"meet_url": "https://m.invalid/?a=1"}):
            with self.subTest(change=change), override_settings(CRM_CALLS={**self.calls, **change}):
                self.assertFalse(conf.current().available)
        (self.secrets / "calls_livekit_secret").write_text("short")
        self.assertFalse(conf.current().available)

    def test_a_secret_is_never_printed_and_limits_are_checked(self):
        self.assertNotIn(SECRET, repr(conf.current()))
        self.assertNotIn(KEY, repr(conf.current()))
        with override_settings(CRM_CALLS={**self.calls, "guest_cap": 0}), self.assertRaises(ValueError):
            conf.current()
        self.assertEqual(conf.current().audio_retention_days, 0)  # Keep audio

    def test_join_tokens_carry_the_seat_and_the_role_grants(self):
        token = mint_join_token(conf.current(), room="abc", identity="s1", role="guest", name="Ann", now=1000)
        claims = jwt.decode(token, SECRET, algorithms=["HS256"], issuer=KEY, options={"verify_exp": False,
                                                                                    "verify_nbf": False})
        self.assertEqual((claims["sub"], claims["name"], claims["exp"] - claims["nbf"]), ("s1", "Ann", 600))
        self.assertEqual(claims["video"], {"room": "abc", "roomJoin": True, "canPublish": True, "canSubscribe": True,
                                           "canPublishData": False})
        host = jwt.decode(mint_join_token(conf.current(), room="abc", identity="h", role="host", name="H"), SECRET,
                          algorithms=["HS256"], issuer=KEY)
        self.assertTrue(host["video"]["roomAdmin"])


class CallsFixture(CallsSettingsMixin):
    def setUp(self):
        super().setUp()
        self.media = mock.Mock(spec=livekit.Client)
        patcher = mock.patch.object(livekit, "client", return_value=self.media)
        patcher.start()
        self.addCleanup(patcher.stop)
        User = get_user_model()
        self.staff = User.objects.create_user(email="staff@example.invalid", password=None)
        self.other = User.objects.create_user(email="other@example.invalid", password=None)
        self.tenant, _ = provision_organization(name="Team A", owner_user_id=self.staff.pk, projects=["Team A"])
        self.foreign, _ = provision_organization(name="Team B", owner_user_id=self.other.pk, projects=["Team B"])
        self.project = Project.objects.get(tenant_id=self.tenant)
        self.foreign_project = Project.objects.get(tenant_id=self.foreign)
        self.contact = create_record(actor_id=self.staff.pk, tenant_id=self.tenant, project_id=self.project.pk,
                                     kind="contact", name="Alex Rivers", command_id=uuid4())
        self.scope = {"actor_id": self.staff.pk, "tenant_id": self.tenant, "project_id": self.project.pk}

    def room(self, **kwargs):
        return services.create_room(**self.scope, **kwargs)

    def join(self, room, address="198.51.100.1", **kwargs):
        return services.join(slug=room.slug, address=address, **kwargs)


class RoomServiceTests(CallsFixture, TestCase):
    def test_staff_create_and_enter_as_host_with_a_recorded_room(self):
        room = self.room(title="Intro")
        self.assertTrue(room.recorded and room.link_enabled)
        self.assertEqual(len(room.slug), 12)
        grant = services.enter(**self.scope, room_id=room.id, name="Mark")
        self.assertEqual(grant.state, "joined")
        claims = jwt.decode(grant.token, SECRET, algorithms=["HS256"], issuer=KEY)
        self.assertEqual(claims["video"]["room"], f"crm-{room.pk}")
        self.assertNotIn(room.slug, json.dumps(claims))  # the link is not told to the media server
        self.assertEqual([Room.pk_of(n) for n in (room.media_name, room.slug, "crm-", f"crm-{str(room.pk).upper()}", None)], [room.pk, None, None, None, None])
        self.assertTrue(claims["video"]["roomAdmin"])
        again = services.enter(**self.scope, room_id=room.id, name="Mark")
        self.assertEqual(again.identity, grant.identity)
        self.assertEqual(Seat.objects.filter(room=room).count(), 1)

    def test_no_calls_grant_no_foreign_project_and_no_switched_off_deployment(self):
        ProjectAccess.objects.filter(membership__user=self.staff).update(calls_use=False)
        with self.assertRaises(AccessUnavailable):
            self.room()
        ProjectAccess.objects.filter(membership__user=self.staff).update(calls_use=True)
        for tenant, project in ((self.foreign, self.foreign_project.pk), (self.tenant, self.foreign_project.pk),
                                (self.foreign, self.project.pk)):
            with self.subTest(tenant=tenant, project=project), self.assertRaises(AccessUnavailable):
                services.create_room(actor_id=self.staff.pk, tenant_id=tenant, project_id=project)
        room = self.room()
        with self.assertRaises(AccessUnavailable):
            services.enter(actor_id=self.other.pk, tenant_id=self.tenant, project_id=self.project.pk,
                           room_id=room.id, name="x")
        self.configure(enabled=False)
        with self.assertRaises(services.CallsUnavailable):
            self.room()

    def test_a_personal_link_names_a_person_of_this_project_only(self):
        stranger = create_record(actor_id=self.other.pk, tenant_id=self.foreign, project_id=self.foreign_project.pk,
                                 kind="contact", name="Alex Rivers", command_id=uuid4())
        with self.assertRaises(AccessUnavailable):
            self.room(contact_id=stranger.id)
        room = self.room(contact_id=self.contact.id)
        self.assertAlmostEqual(room.personal_expires_at, timezone.now() + timedelta(days=7),
                               delta=timedelta(minutes=1))

    def test_a_closed_room_admits_nobody(self):
        room = self.room()
        self.assertTrue(services.close(**self.scope, room_id=room.id))
        self.assertFalse(services.close(**self.scope, room_id=room.id))
        with self.assertRaises(AccessUnavailable):
            services.enter(**self.scope, room_id=room.id, name="x")
        with self.assertRaises(services.JoinRefused):
            self.join(room, claim=None)


class PersonalJoinTests(CallsFixture, TestCase):
    def test_the_client_takes_their_seat_once_and_comes_back_with_the_claim(self):
        room = self.room(contact_id=self.contact.id)
        first = self.join(room)
        self.assertEqual(first.state, "joined")
        self.assertTrue(first.claim)
        seat = Seat.objects.get(room=room)
        self.assertEqual((seat.contact_id, seat.role, seat.guest_email), (self.contact.id, "guest", ""))
        self.assertEqual(jwt.decode(first.token, SECRET, algorithms=["HS256"], issuer=KEY)["name"], "Alex Rivers")
        back = self.join(room, claim=first.claim)
        self.assertEqual((back.state, back.identity, back.claim), ("joined", first.identity, None))
        second = self.join(room, address="198.51.100.2")
        self.assertEqual((second.state, second.token), ("waiting", None))
        self.assertEqual(self.join(room, claim="x" * 43).state, "waiting")

    def test_the_host_admits_the_next_device(self):
        room = self.room(contact_id=self.contact.id)
        first = self.join(room)
        self.assertTrue(services.release_personal_seat(**self.scope, room_id=room.id))
        nxt = self.join(room, address="198.51.100.2")
        self.assertEqual(nxt.state, "joined")
        self.assertEqual(nxt.identity, first.identity)
        self.assertEqual(self.join(room, claim=first.claim).state, "waiting")

    def test_an_expired_personal_link_is_refused(self):
        room = self.room(contact_id=self.contact.id)
        Room.objects.filter(pk=room.pk).update(personal_expires_at=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(services.JoinRefused):
            self.join(room)


class GeneralJoinTests(CallsFixture, TestCase):
    form = {"name": "Dana Guest", "email": "Dana@Example.invalid", "phone": "+1 555 0100"}

    def test_strangers_need_a_challenge_configured_and_passed(self):
        room = self.room()
        with self.assertRaises(services.JoinRefused):
            self.join(room, challenge_passed=True, **self.form)
        self.turnstile()
        with self.assertRaises(services.JoinRefused):
            self.join(room, challenge_passed=False, **self.form)
        grant = self.join(room, challenge_passed=True, **self.form)
        self.assertEqual(grant.state, "joined")
        seat = Seat.objects.get(room=room)
        self.assertEqual((seat.guest_name, seat.guest_email, seat.contact_id), ("Dana Guest", "Dana@Example.invalid",
                                                                                None))
        again = self.join(room, claim=grant.claim)
        self.assertEqual(again.identity, grant.identity)

    def test_a_bad_form_a_full_room_and_a_switched_off_link_are_refused_alike(self):
        self.turnstile()
        room = self.room()
        for bad in ({**self.form, "email": "not-an-email"}, {**self.form, "name": " "}, {**self.form, "phone": "x"}):
            with self.subTest(bad=bad), self.assertRaises(services.JoinRefused):
                self.join(room, challenge_passed=True, **bad)
        self.configure(guest_cap=1, room_join_limit=100)
        self.turnstile()
        self.join(room, challenge_passed=True, **self.form)
        with self.assertRaises(services.JoinRefused):
            self.join(room, address="198.51.100.9", challenge_passed=True, **self.form)
        Room.objects.filter(pk=room.pk).update(link_enabled=False)
        with self.assertRaises(services.JoinRefused):
            self.join(room, challenge_passed=True, **self.form)

    def test_guessing_links_spends_the_address_budget(self):
        self.configure(lookup_limit=3)
        for _ in range(3):
            with self.assertRaises(services.JoinRefused):
                services.join(slug="nosuchroom00", address="203.0.113.7")
        room = self.room(contact_id=self.contact.id)
        with self.assertRaises(services.throttle.RateLimited):
            self.join(room, address="203.0.113.7")
        self.assertEqual(self.join(room, address="203.0.113.8").state, "joined")


@override_settings(ROOT_URLCONF="cmdop_crm.calls.urls")
class CallsHTTPTests(CallsFixture, TestCase):
    def as_staff(self, method, path, body=None, user=None):
        token = str(AccessToken.for_user(user or self.staff))
        kwargs = {"HTTP_HOST": "localhost", "HTTP_AUTHORIZATION": f"Bearer {token}"}
        if method == "post":
            return self.client.post(path, data=json.dumps(body or {}), content_type="application/json", **kwargs)
        return self.client.get(path, **kwargs)

    def public(self, slug, body, address="198.51.100.1"):
        return self.client.post(f"/calls/join/{slug}/", data=json.dumps(body), content_type="application/json",
                                HTTP_HOST="localhost", REMOTE_ADDR=address)

    def base(self, tenant=None, project=None):
        return f"/apix/crm/tenants/{tenant or self.tenant}/projects/{project or self.project.pk}/calls/"

    def test_staff_start_a_personal_call_and_the_client_joins_by_its_link(self):
        access = self.as_staff("get", self.base() + "access/")
        self.assertEqual(access.json(), {"available": True, "canUse": True})
        self.assertEqual(access["Cache-Control"], "private, no-store")
        made = self.as_staff("post", self.base() + "rooms/", {"title": "Intro", "contactId": str(self.contact.id)})
        self.assertEqual(made.status_code, 200, made.content)
        body = made.json()
        self.assertEqual(body["joinUrl"], f"https://meet.example.invalid/j/{body['slug']}")
        self.assertTrue(body["personal"] and body["recorded"])
        host = self.as_staff("post", self.base() + f"rooms/{body['roomId']}/enter/")
        self.assertEqual((host.status_code, host.json()["serverUrl"]), (200, "wss://crm-rtc.example.invalid"))
        guest = self.public(body["slug"], {})
        self.assertEqual(guest.json()["state"], "joined")
        self.assertIn("claim", guest.json())
        self.assertEqual(self.public(body["slug"], {}, address="198.51.100.2").json(), {"state": "waiting"})
        self.assertEqual(self.as_staff("post", self.base() + f"rooms/{body['roomId']}/release-seat/").json(),
                         {"released": True})
        close = self.base() + f"rooms/{body['roomId']}/close/"
        self.media.delete_room.side_effect = livekit.LiveKitUnavailable("down")
        self.assertEqual(self.as_staff("post", close).status_code, 503)
        self.assertEqual(self.public(body["slug"], {}).status_code, 403)  # the link is closed all the same
        self.media.delete_room.side_effect = None
        self.assertEqual(self.as_staff("post", close).json(), {"closed": False})  # asked again, the call ends
        self.assertEqual(self.media.delete_room.call_args_list, [mock.call(f"crm-{body['roomId']}")] * 2)
        self.assertEqual(self.public(body["slug"], {}).status_code, 403)

    def test_every_staff_route_refuses_the_other_organization(self):
        room = self.room()
        for path, method in (("access/", "get"), ("rooms/", "post"), (f"rooms/{room.id}/enter/", "post"),
                             (f"rooms/{room.id}/close/", "post"), (f"rooms/{room.id}/release-seat/", "post")):
            for tenant, project in ((self.foreign, self.foreign_project.pk), (self.foreign, self.project.pk)):
                with self.subTest(path=path, tenant=tenant):
                    response = self.as_staff(method, self.base(tenant, project) + path, user=self.staff)
                    self.assertEqual(response.status_code, 403, response.content)
            other = self.as_staff(method, self.base() + path, user=self.other)
            self.assertEqual(other.status_code, 403)
        ProjectAccess.objects.filter(project=self.project, membership__user=self.staff).update(calls_use=False)
        self.assertEqual(self.as_staff("get", self.base() + "access/").json(), {"available": True, "canUse": False})
        self.assertEqual(self.as_staff("post", self.base() + "rooms/").status_code, 403)
        self.assertEqual(Room.objects.get(pk=room.pk).state, "open")

    def test_a_room_that_is_gone_has_ended_and_one_that_stays_has_not(self):
        media = livekit.Client(conf.current())
        with mock.patch.object(livekit.Client, "_call", side_effect=[livekit.LiveKitUnavailable("404"), {}]) as call:
            media.delete_room("abc")
        self.assertEqual([c.args[1] for c in call.call_args_list], ["DeleteRoom", "ListRooms"])
        with mock.patch.object(livekit.Client, "_call", side_effect=[livekit.LiveKitUnavailable("500"), {"rooms": [{"name": "abc"}]}]):
            self.assertRaises(livekit.LiveKitUnavailable, media.delete_room, "abc")

    @override_settings(MIDDLEWARE=[])
    def test_guests_behind_the_page_count_apart(self):
        """In production every join comes from the guest page's own address. Each guest spends their own tries, and nobody names another address
        from outside Cloudflare."""
        from django_cfg.core.edge import cloudflare_networks

        cloudflare = str(cloudflare_networks()[0].network_address + 1)
        proxy, page = "10.240.0.9", "10.240.3.42"

        def join(guest, edge=cloudflare, **more):
            return self.client.post("/calls/join/nosuchroom00/", data="{}", content_type="application/json", HTTP_HOST="localhost", REMOTE_ADDR=page,
                                    HTTP_X_FORWARDED_FOR=f"{guest}, {edge}, {proxy}", HTTP_CF_CONNECTING_IP=guest, **more).status_code

        self.configure(lookup_limit=3)
        with self.assertNoLogs("django.request"):  # the link stands in the address
            join("203.0.113.9")
        self.assertEqual([join("203.0.113.7") for _ in range(4)], [403, 403, 403, 429])
        self.assertEqual(join("203.0.113.8"), 403)
        # Past Cloudflare the claimed address is not believed: all such tries count for the one that made them.
        self.assertEqual([join(f"203.0.113.{n}", edge="198.51.100.9") for n in range(20, 24)], [403, 403, 403, 429])

    def test_the_public_join_says_the_same_for_every_refusal(self):
        self.turnstile()
        room = self.room()
        closed = self.room()
        services.close(**self.scope, room_id=closed.id)
        answers = set()
        for slug, body in (("nosuchroom00", {}), (closed.slug, {}), (room.slug, {"name": "x"}),
                           (room.slug, {"unexpected": 1}), (room.slug, {"name": "Dana", "email": "d@x.invalid"})):
            response = self.public(slug, body)
            answers.add((response.status_code, response.content))
        self.assertEqual(answers, {(403, b'{"detail":"Join unavailable."}')})
        with mock.patch("cmdop_crm.calls.api.verify_challenge", return_value=True):
            joined = self.public(room.slug, {"name": "Dana", "email": "dana@example.invalid", "challenge": "ok"})
        self.assertEqual(joined.json()["state"], "joined")
        self.assertEqual(self.client.post(f"/calls/join/{room.slug}/", data="x" * 5000,
                                          content_type="application/json", HTTP_HOST="localhost").status_code, 403)
