"""Calls: guest sweep, person erasure, queues and the call detail."""
import json
from datetime import timedelta
from io import StringIO
from uuid import uuid4

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.calls import erasure, people, reads, services
from cmdop_crm.calls.models import Room, Seat

from .test_people import SeatPeopleFixture


class SweepTests(SeatPeopleFixture, TestCase):
    def test_only_old_unlinked_guests_go_and_only_once(self):
        linked = self.guest_seat(self.general, address="198.51.100.5", name="Linked", email="l@example.invalid")
        people.link_seat(**self.scope, room_id=self.general.id, seat_id=linked.id, contact_id=self.contact.id)
        fresh = self.guest_seat(self.general, address="198.51.100.6", name="Fresh", email="f@example.invalid")
        services.enter(**self.scope, room_id=self.general.id, name="Host")
        old = timezone.now() - timedelta(days=91)
        Seat.objects.filter(pk__in=[self.guest.pk, linked.pk]).update(created_at=old)
        Seat.objects.filter(user=self.staff).update(created_at=old)
        self.assertEqual(erasure.sweep_guests(), 1)
        self.assertFalse(Seat.objects.filter(pk=self.guest.pk).exists())
        self.assertEqual(set(Seat.objects.filter(room=self.general).values_list("pk", flat=True)),
                         {linked.pk, fresh.pk, Seat.objects.get(user=self.staff).pk})
        self.assertEqual(erasure.sweep_guests(), 0)
        self.configure(guest_retention_days=1)
        Seat.objects.filter(pk=fresh.pk).update(created_at=timezone.now() - timedelta(days=2))
        out = StringIO()
        call_command("calls_sweep", stdout=out)
        self.assertEqual(out.getvalue().strip(), "calls sweep: 1 guest seat(s) erased, 0 event id(s) forgotten")
        self.assertTrue(Room.objects.filter(pk=self.general.pk).exists())


class ErasureTests(SeatPeopleFixture, TestCase):
    def test_a_person_leaves_every_call_of_their_organization_and_nothing_else_changes(self):
        personal = self.room(contact_id=self.contact.id)
        self.join(personal)
        people.link_seat(**self.scope, room_id=self.general.id, seat_id=self.guest.id, contact_id=self.contact.id)
        foreign_room = services.create_room(actor_id=self.other.pk, tenant_id=self.foreign,
                                            project_id=self.foreign_project.pk)
        result = erasure.erase_person(tenant_id=self.tenant, contact_id=self.contact.id)
        self.assertEqual(result, {"seats": 2, "rooms": 1, "closed": 1})
        personal.refresh_from_db()
        self.assertEqual((personal.contact_id, personal.personal_expires_at, personal.state), (None, None, "closed"))
        for seat in Seat.objects.filter(room__in=[personal, self.general], role="guest"):
            self.assertEqual((seat.contact_id, seat.guest_name, seat.guest_email, seat.guest_phone, seat.claim_sha256,
                              seat.linked_by_id), (None, "Erased person", "", "", "", None))
        self.assertEqual(people.person_calls(**self.scope, contact_id=self.contact.id), [])
        self.assertEqual(Room.objects.get(pk=foreign_room.pk).state, "open")
        self.assertEqual(erasure.erase_person(tenant_id=self.tenant, contact_id=self.contact.id),
                         {"seats": 0, "rooms": 0, "closed": 0})
        old = timezone.now() - timedelta(days=400)
        Seat.objects.update(created_at=old)
        erasure.sweep_guests()
        self.assertEqual(Seat.objects.filter(guest_name="Erased person").count(), 2)  # the call's shape stays

    def test_another_organization_cannot_erase_this_one(self):
        self.join(self.room(contact_id=self.contact.id))
        self.assertEqual(erasure.erase_person(tenant_id=self.foreign, contact_id=self.contact.id),
                         {"seats": 0, "rooms": 0, "closed": 0})
        self.assertTrue(Seat.objects.filter(contact_id=self.contact.id).exists())


class QueueTests(SeatPeopleFixture, TestCase):
    def ids(self, queue, after=None):
        items, cursor = reads.list_calls(**self.scope, queue=queue, after=after)
        return [i.id for i in items], cursor

    def test_live_follow_up_and_all(self):
        personal = self.room(contact_id=self.contact.id)
        self.join(personal)
        closed = self.room(title="Done")
        services.close(**self.scope, room_id=closed.id)
        self.assertEqual(set(self.ids("live")[0]), {self.general.id, personal.id})
        self.assertEqual(self.ids("follow-up")[0], [self.general.id])
        self.assertEqual(set(self.ids("all")[0]), {self.general.id, personal.id, closed.id})
        people.add_seat_to_people(**self.scope, room_id=self.general.id, seat_id=self.guest.id, command_id=uuid4())
        self.assertEqual(self.ids("follow-up")[0], [])
        row = [r for r in reads.list_calls(**self.scope, queue="all")[0] if r.id == personal.id][0]
        self.assertEqual((row.personal, row.seats, row.unlinked_guests, row.people), (True, 1, 0, ("Alex Rivers",)))

    def test_pages_are_stable_and_the_cursor_stays_in_the_project(self):
        rooms = [self.room(title=f"r{i}") for i in range(reads.PAGE + 3)]
        first, cursor = self.ids("all")
        self.assertEqual(len(first), reads.PAGE)
        second, end = self.ids("all", cursor)
        self.assertIsNone(end)
        self.assertEqual(len(set(first) | set(second)), len(rooms) + 1)
        foreign = services.create_room(actor_id=self.other.pk, tenant_id=self.foreign,
                                       project_id=self.foreign_project.pk)
        for bad in (str(foreign.id), "x", str(uuid4()), str(cursor).upper()):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ids("all", bad)
        with self.assertRaises(ValueError):
            self.ids("unknown")

    def test_lists_need_the_calls_grant(self):
        ProjectAccess.objects.filter(membership__user=self.staff).update(calls_use=False)
        with self.assertRaises(AccessUnavailable):
            self.ids("all")


@override_settings(ROOT_URLCONF="cmdop_crm.calls.urls")
class ListHTTPTests(SeatPeopleFixture, TestCase):
    def get(self, path, user=None):
        token = str(AccessToken.for_user(user or self.staff))
        return self.client.get(path, HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")

    def base(self, tenant=None, project=None):
        return f"/apix/crm/tenants/{tenant or self.tenant}/projects/{project or self.project.pk}/calls/"

    def test_list_and_detail(self):
        listed = self.get(self.base() + "list/?queue=follow-up")
        self.assertEqual(listed.status_code, 200, listed.content)
        self.assertEqual([c["roomId"] for c in listed.json()["calls"]], [str(self.general.id)])
        self.assertEqual(listed["Cache-Control"], "private, no-store")
        detail = self.get(self.base() + f"rooms/{self.general.id}/")
        body = detail.json()
        self.assertEqual((body["title"], body["state"], body["personal"]), ("Open call", "open", None))
        self.assertTrue(body["joinUrl"].endswith(self.general.slug))
        self.assertEqual([s["kind"] for s in body["seats"]], ["guest"])
        for bad in ("?queue=nope", "?after=x", "?queue=all&queue=live", "?other=1"):
            self.assertEqual(self.get(self.base() + "list/" + bad).status_code, 400, bad)

    def test_the_other_organization_reads_no_list_and_no_detail(self):
        for path in ("list/", f"rooms/{self.general.id}/"):
            for tenant, project in ((self.foreign, self.foreign_project.pk), (self.foreign, self.project.pk)):
                self.assertEqual(self.get(self.base(tenant, project) + path).status_code, 403, path)
            self.assertEqual(self.get(self.base() + path, user=self.other).status_code, 403, path)
        foreign = services.create_room(actor_id=self.other.pk, tenant_id=self.foreign,
                                       project_id=self.foreign_project.pk)
        self.assertEqual(self.get(self.base() + f"rooms/{foreign.id}/").status_code, 403)
        self.assertNotIn(str(foreign.id), json.dumps(self.get(self.base() + "list/").json()))
