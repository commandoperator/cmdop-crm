"""Calls: a call's seats tied to People of its project, by staff, never by a match alone."""
import json
from uuid import uuid4

from django.test import TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.calls import people, services
from cmdop_crm.calls.models import Seat
from cmdop_crm.crm.apps.contacts.channels import add_channel
from cmdop_crm.crm.apps.contacts.models import Contact, ContactChannel, ContactRestriction
from cmdop_crm.crm.apps.contacts.services import create_record

from .test_calls import CallsFixture

FORM = {"name": "Dana Guest", "email": "dana@example.invalid", "phone": "+1 555 010 0199"}


class SeatPeopleFixture(CallsFixture):
    def setUp(self):
        super().setUp()
        self.turnstile()
        self.general = self.room(title="Open call")
        self.guest = self.guest_seat(self.general)

    def guest_seat(self, room, address="198.51.100.1", **form):
        grant = self.join(room, address=address, challenge_passed=True, **{**FORM, **form})
        return Seat.objects.get(room=room, identity=grant.identity)

    def person(self, name, email=None, project=None, tenant=None, actor=None):
        scope = {"actor_id": actor or self.staff.pk, "tenant_id": tenant or self.tenant,
                 "project_id": project or self.project.pk}
        card = create_record(**scope, kind="contact", name=name, command_id=uuid4())
        if email:
            add_channel(**scope, contact_id=card.id, kind="email", value=email, command_id=uuid4())
        return card

    def seats(self, room=None):
        return {s.id: s for s in people.read_seats(**self.scope, room_id=(room or self.general).id)}


class SuggestionTests(SeatPeopleFixture, TestCase):
    def test_a_known_address_is_suggested_and_never_applied(self):
        known = self.person("Dana Known", "dana@EXAMPLE.invalid")
        view = self.seats()[self.guest.id]
        self.assertEqual((view.kind, view.contact_id), ("guest", None))
        self.assertEqual(view.suggestions, ((known.id, "Dana Known"),))
        self.assertIsNone(Seat.objects.get(pk=self.guest.pk).contact_id)
        # The local part keeps its case in the directory: another spelling is another address.
        self.person("Not Dana", "DANA@example.invalid")
        self.assertEqual(self.seats()[self.guest.id].suggestions, ((known.id, "Dana Known"),))

    def test_other_projects_and_organizations_are_never_suggested(self):
        self.person("Other org Dana", "dana@example.invalid", project=self.foreign_project.pk, tenant=self.foreign,
                    actor=self.other.pk)
        retired = self.person("Retired Dana", "dana@example.invalid")
        ContactChannel.objects.filter(contact_id=retired.id).update(enabled=False)
        self.assertEqual(self.seats()[self.guest.id].suggestions, ())

    def test_a_phone_suggests_only_as_an_explicit_number(self):
        card = self.person("Phone Dana")
        add_channel(**self.scope, contact_id=card.id, kind="phone", value="+15550100199", command_id=uuid4())
        self.assertEqual(self.seats()[self.guest.id].suggestions, ((card.id, "Phone Dana"),))


class LinkTests(SeatPeopleFixture, TestCase):
    def test_link_names_the_speaker_and_unlink_returns_the_guest(self):
        known = self.person("Dana Known", "dana@example.invalid")
        linked = people.link_seat(**self.scope, room_id=self.general.id, seat_id=self.guest.id, contact_id=known.id)
        self.assertEqual((linked.kind, linked.name, linked.contact_id, linked.suggestions),
                         ("linked", "Dana Known", known.id, ()))
        calls = people.person_calls(**self.scope, contact_id=known.id)
        self.assertEqual([c.room_id for c in calls], [self.general.id])
        back = people.unlink_seat(**self.scope, room_id=self.general.id, seat_id=self.guest.id)
        self.assertEqual((back.kind, back.name, back.contact_id), ("guest", "Dana Guest", None))
        self.assertEqual(people.person_calls(**self.scope, contact_id=known.id), [])

    def test_a_person_of_another_organization_and_a_taken_person_are_refused(self):
        foreign = self.person("Foreign", project=self.foreign_project.pk, tenant=self.foreign, actor=self.other.pk)
        with self.assertRaises(AccessUnavailable):
            people.link_seat(**self.scope, room_id=self.general.id, seat_id=self.guest.id, contact_id=foreign.id)
        known = self.person("Dana Known")
        second = self.guest_seat(self.general, address="198.51.100.5", name="Second", email="s@example.invalid")
        people.link_seat(**self.scope, room_id=self.general.id, seat_id=self.guest.id, contact_id=known.id)
        with self.assertRaises(people.SeatTaken):
            people.link_seat(**self.scope, room_id=self.general.id, seat_id=second.id, contact_id=known.id)

    def test_the_personal_seat_and_staff_are_not_relinked_and_a_personal_seat_never_unlinks(self):
        personal = self.room(contact_id=self.contact.id)
        self.join(personal)
        seat = Seat.objects.get(room=personal)
        other = self.person("Someone")
        with self.assertRaises(AccessUnavailable):
            people.link_seat(**self.scope, room_id=personal.id, seat_id=seat.id, contact_id=other.id)
        with self.assertRaises(AccessUnavailable):
            people.unlink_seat(**self.scope, room_id=personal.id, seat_id=seat.id)
        self.assertEqual(self.seats(personal)[seat.id].kind, "client")
        services.enter(**self.scope, room_id=personal.id, name="Host")
        host = Seat.objects.get(room=personal, user=self.staff)
        with self.assertRaises(AccessUnavailable):
            people.link_seat(**self.scope, room_id=personal.id, seat_id=host.id, contact_id=other.id)

    def test_without_directory_read_or_calls_grant_nothing_is_read_or_changed(self):
        for grants in ({"calls_use": False}, {"directory_read": False, "directory_create": False,
                                              "directory_identity_change": False, "directory_relation_change": False,
                                              "restriction_release": False, "channel_change": False,
                                              "assistant_use": False, "calls_use": False}):
            ProjectAccess.objects.filter(membership__user=self.staff).update(**grants)
            with self.subTest(grants=grants), self.assertRaises(AccessUnavailable):
                people.read_seats(**self.scope, room_id=self.general.id)
        with self.assertRaises(AccessUnavailable):
            people.person_calls(**self.scope, contact_id=self.contact.id)


class AddToPeopleTests(SeatPeopleFixture, TestCase):
    def test_add_creates_one_person_with_the_seat_channels_and_a_repeat_returns_it(self):
        command = uuid4()
        added = people.add_seat_to_people(**self.scope, room_id=self.general.id, seat_id=self.guest.id,
                                          command_id=command)
        self.assertEqual((added.kind, added.name), ("linked", "Dana Guest"))
        contact = Contact.objects.get(pk=added.contact_id)
        self.assertEqual(contact.tenant_id, self.tenant)
        self.assertEqual(set(ContactChannel.objects.filter(contact=contact).values_list("kind", "lookup")),
                         {("email", "dana@example.invalid"), ("phone", "+15550100199")})
        again = people.add_seat_to_people(**self.scope, room_id=self.general.id, seat_id=self.guest.id,
                                          command_id=command)
        self.assertEqual(again.contact_id, added.contact_id)
        self.assertEqual(Contact.objects.filter(name="Dana Guest").count(), 1)

    def test_a_held_address_refuses_the_add_and_offers_the_person(self):
        known = self.person("Dana Known", "dana@example.invalid")
        with self.assertRaises(people.AddressHeld) as held:
            people.add_seat_to_people(**self.scope, room_id=self.general.id, seat_id=self.guest.id,
                                      command_id=uuid4())
        self.assertEqual(held.exception.suggestions, ((known.id, "Dana Known"),))
        self.assertIsNone(Seat.objects.get(pk=self.guest.pk).contact_id)

    def test_add_needs_the_create_and_channel_grants(self):
        ProjectAccess.objects.filter(membership__user=self.staff).update(directory_create=False)
        with self.assertRaises(AccessUnavailable):
            people.add_seat_to_people(**self.scope, room_id=self.general.id, seat_id=self.guest.id,
                                      command_id=uuid4())
        self.assertFalse(Contact.objects.filter(name="Dana Guest").exists())


class RestrictionTests(SeatPeopleFixture, TestCase):
    def test_no_personal_link_for_a_do_not_contact_person_or_an_unknown_flag(self):
        for blocked in (True, None):
            ContactRestriction.objects.update_or_create(
                tenant_id=self.tenant, contact_id=self.contact.id, flag="contact", defaults={"blocked": blocked})
            with self.subTest(blocked=blocked), self.assertRaises(services.ContactRestricted):
                self.room(contact_id=self.contact.id)
        ContactRestriction.objects.filter(contact_id=self.contact.id).update(blocked=False)
        self.assertIsNotNone(self.room(contact_id=self.contact.id).personal_expires_at)
        ContactRestriction.objects.filter(contact_id=self.contact.id).update(flag="followup", blocked=True)
        self.assertIsNotNone(self.room(contact_id=self.contact.id).personal_expires_at)


@override_settings(ROOT_URLCONF="cmdop_crm.calls.urls")
class PeopleHTTPTests(SeatPeopleFixture, TestCase):
    def post(self, path, body=None, user=None):
        token = str(AccessToken.for_user(user or self.staff))
        return self.client.post(path, data=json.dumps(body or {}), content_type="application/json",
                                HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")

    def get(self, path, user=None):
        token = str(AccessToken.for_user(user or self.staff))
        return self.client.get(path, HTTP_HOST="localhost", HTTP_AUTHORIZATION=f"Bearer {token}")

    def base(self, tenant=None, project=None):
        return f"/apix/crm/tenants/{tenant or self.tenant}/projects/{project or self.project.pk}/calls/"

    def test_seats_link_add_and_history_over_http(self):
        known = self.person("Dana Known", "dana@example.invalid")
        room = self.base() + f"rooms/{self.general.id}/"
        seats = self.get(room + "seats/")
        self.assertEqual(seats.status_code, 200, seats.content)
        guest = [s for s in seats.json()["seats"] if s["seatId"] == str(self.guest.id)][0]
        self.assertEqual(guest["suggestions"], [{"contactId": str(known.id), "name": "Dana Known"}])
        held = self.post(room + f"seats/{self.guest.id}/add-to-people/", {"commandId": str(uuid4())})
        self.assertEqual(held.status_code, 409)
        self.assertEqual(held.json()["suggestions"], [{"contactId": str(known.id), "name": "Dana Known"}])
        linked = self.post(room + f"seats/{self.guest.id}/link/", {"contactId": str(known.id)})
        self.assertEqual((linked.status_code, linked.json()["kind"]), (200, "linked"))
        history = self.get(self.base() + f"people/{known.id}/")
        self.assertEqual([c["roomId"] for c in history.json()["calls"]], [str(self.general.id)])
        self.assertEqual(self.post(room + f"seats/{self.guest.id}/unlink/").json()["kind"], "guest")
        restricted = self.post(self.base() + "rooms/", {"contactId": str(known.id)})
        self.assertEqual(restricted.status_code, 200)
        ContactRestriction.objects.create(tenant_id=self.tenant, contact_id=known.id, flag="contact", blocked=True)
        self.assertEqual(self.post(self.base() + "rooms/", {"contactId": str(known.id)}).status_code, 409)

    def test_the_other_organization_reaches_no_seat_and_no_history(self):
        room = f"rooms/{self.general.id}/"
        for path in (room + "seats/", f"people/{self.contact.id}/"):
            for tenant, project in ((self.foreign, self.foreign_project.pk), (self.foreign, self.project.pk)):
                with self.subTest(path=path, tenant=tenant):
                    self.assertEqual(self.get(self.base(tenant, project) + path).status_code, 403)
            self.assertEqual(self.get(self.base() + path, user=self.other).status_code, 403)
        for path, body in ((room + f"seats/{self.guest.id}/link/", {"contactId": str(self.contact.id)}),
                           (room + f"seats/{self.guest.id}/add-to-people/", {"commandId": str(uuid4())})):
            self.assertEqual(self.post(self.base() + path, body, user=self.other).status_code, 403)
        self.assertIsNone(Seat.objects.get(pk=self.guest.pk).contact_id)
