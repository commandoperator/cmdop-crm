"""Notes beside a contact, a company, a lead and a deal: rights, idempotency, taking off and back, merge and erasure."""
import json
from uuid import uuid4

from django.test import TestCase
from rest_framework_simplejwt.tokens import AccessToken

from .test_services import SalesServiceFixture  # first: skips the module without the sales app

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import Contact, Note
from cmdop_crm.crm.apps.contacts.notes import LIST_LIMIT, add_note, read_notes, set_note_present
from cmdop_crm.crm.apps.contacts.presence import set_presence
from cmdop_crm.crm.apps.contacts.services import CommandConflict, create_record
from cmdop_crm.crm.erasure import erase_person


class NotesTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.rights()
        lead, _ = self.intake()
        company = create_record(**self.scope, kind="company", name="Lee Studio", command_id=uuid4())
        self.records = {"contact": self.person.contact_id, "company": company.id, "deal": self.convert(self.intake(key="form:9")[0]).deal_id, "lead": lead}

    def rights(self, **changes):
        ProjectAccess.objects.filter(project=self.project, membership__user=self.user).update(
            **{"directory_read": True, "directory_create": True} | changes)

    def add(self, kind="contact", text="Called, ask again in March", key=None, record=None, **scope):
        return add_note(**(self.scope | scope), kind=kind, record_id=record or self.records[kind], text=text, command_id=key or uuid4())

    def read(self, kind="contact", record=None, **scope):
        return read_notes(**(self.scope | scope), kind=kind, record_id=record or self.records[kind])

    def test_each_kind_has_its_own_notes_newest_first_and_a_repeat_adds_nothing(self):
        for kind in self.records:
            with self.subTest(kind=kind):
                key = uuid4()
                self.add(kind, "  First\r\nline  ", key)
                self.add(kind, "First\nline", key)
                second = self.add(kind, "Second")
                self.assertEqual([(n.text, n.mine) for n in second.items], [("Second", True), ("First\nline", True)])
                self.assertEqual((second.may_change, second.truncated), (True, False))
                with self.assertRaises(CommandConflict):
                    self.add(kind, "Other words", key)
        self.assertEqual(Note.objects.count(), 8)

    def test_a_note_is_taken_off_and_brought_back(self):
        note = self.add().items[0]
        change = lambda present, **more: set_note_present(  # noqa: E731
            **self.scope, **({"kind": "contact", "record_id": self.records["contact"], "note_id": note.id} | more), present=present)
        self.assertEqual((change(False).items, change(False).items), ((), ()))
        row = Note.objects.get()
        self.assertEqual((row.text, row.removed_by_id), (note.text, self.user.pk))
        self.assertEqual([n.id for n in change(True).items], [note.id])
        for more in ({"kind": "lead", "record_id": self.records["lead"]}, {"note_id": uuid4()}, {"record_id": self.elsewhere.contact_id}):
            with self.assertRaises(AccessUnavailable):
                change(False, **more)
        self.assertEqual(len(self.read().items), 1)

    def test_only_plain_words_of_a_sane_length(self):
        for text in ("", "  \n ", "x" * 4001, "a\x00b", "\ud800", None, 5):
            with self.subTest(text=repr(text)[:20]), self.assertRaises(ValueError):
                self.add(text=text)
        for kind in ("thread", "", None):
            with self.assertRaises(ValueError):
                self.read(kind, record=uuid4())
        self.assertEqual(Note.objects.count(), 0)

    def test_the_rights_of_the_record_decide(self):
        self.add(), self.add("lead")
        self.rights(directory_create=False)
        self.assertEqual((self.read().may_change, len(self.read().items)), (False, 1))
        with self.assertRaises(AccessUnavailable):
            self.add()
        self.add("deal")
        self.sales(self.project, read=True)
        self.assertFalse(self.read("lead").may_change)
        with self.assertRaises(AccessUnavailable):
            self.add("lead")
        self.sales(self.project, read=False)
        for kind in ("lead", "deal"):
            with self.assertRaises(AccessUnavailable):
                self.read(kind)
        self.rights(directory_read=False, directory_create=False)
        with self.assertRaises(AccessUnavailable):
            self.read()

    def test_another_project_and_a_removed_person_show_nothing(self):
        self.add()
        with self.assertRaises(AccessUnavailable):
            self.read(project_id=self.sibling.pk)
        with self.assertRaises(AccessUnavailable):
            self.read(record=self.elsewhere.contact_id)
        other = create_record(**self.scope, kind="contact", name="Dakota Reyes", command_id=uuid4()).id
        self.add(record=other)
        set_presence(**self.scope, kind="contact", record_id=other, present=False, command_id=uuid4())
        with self.assertRaises(AccessUnavailable):
            self.read(record=other)
        set_presence(**self.scope, kind="contact", record_id=other, present=True, command_id=uuid4())
        self.assertEqual(len(self.read(record=other).items), 1)

    def test_a_merged_persons_notes_go_on_with_the_one_who_stayed(self):
        first, second = (create_record(**self.scope, kind="contact", name=n, command_id=uuid4()).id for n in ("Dakota R", "D Reyes"))
        self.add(record=first, text="Old card"), self.add(record=second, text="Older card")
        Contact.objects.filter(pk=second).update(merged_into=first)
        Contact.objects.filter(pk=first).update(merged_into=self.records["contact"])
        self.assertEqual({n.text for n in self.read().items}, {"Old card", "Older card"})

    def test_a_long_list_says_that_there_is_more(self):
        Note.objects.bulk_create(Note(tenant=self.tenant, project=self.project, kind="contact", record_id=self.records["contact"], author=self.user,
                                      text=f"n{n}", command_id=uuid4()) for n in range(LIST_LIMIT + 1))
        page = self.read()
        self.assertEqual((len(page.items), page.truncated), (LIST_LIMIT, True))

    def test_erasing_a_person_empties_what_was_written_about_them(self):
        self.add(text="Morgan has a dog"), self.add("lead", "Morgan rang"), self.add("company", "Keeps"), self.add("deal", "Morgan pays late")
        done = erase_person(tenant_id=self.tenant.pk, project_id=self.project.pk, contact_id=self.records["contact"], apply=True)
        self.assertEqual((done.notes, done.deal_notes), (1, 1))
        erase_person(tenant_id=self.tenant.pk, project_id=self.project.pk, intake_key="form:1", apply=True)
        self.assertEqual(set(Note.objects.values_list("kind", "text")), {("contact", "erased"), ("lead", "erased"), ("company", "Keeps"), ("deal", "Morgan pays late")})

    def test_over_http(self):
        path = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/notes/lead/{self.records['lead']}/"
        auth = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}", "HTTP_HOST": "localhost"}
        post = lambda tail, body, **more: self.client.post(path + tail, json.dumps(body), content_type="application/json", **(auth | more))  # noqa: E731
        body = {"commandId": str(uuid4()), "text": "Rang back"}
        self.assertEqual(self.client.get(path, HTTP_HOST="localhost").status_code, 401)
        self.assertEqual(post("", body | {"extra": 1}).status_code, 400)
        done = post("", body)
        self.assertEqual((done.status_code, done.json()["items"][0]["text"], done.json()["mayChange"]), (200, "Rang back", True), done.content)
        self.assertEqual(post("", body | {"text": "x"}).status_code, 409)
        note = done.json()["items"][0]["id"]
        self.assertEqual(post(f"{note}/presence/", {"present": False}).json()["items"], [])
        self.assertEqual(len(post(f"{note}/presence/", {"present": True}).json()["items"]), 1)
        listed = self.client.get(path, **auth)
        self.assertEqual((listed.status_code, listed["Cache-Control"]), (200, "private, no-store"))
        self.assertEqual(self.client.get(path.replace("/lead/", "/thread/"), **auth).status_code, 400)
        self.assertEqual(self.client.get(path.replace(str(self.project.pk), str(self.sibling.pk)), **auth).status_code, 403)
