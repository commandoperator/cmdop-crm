"""The live path for new leads: signed, once, fixed, and quiet about the person."""
import io
import json
from pathlib import Path
import tempfile
import time
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.core.management import CommandError, call_command
from django.db import DatabaseError, IntegrityError, connection
from django.test import Client, SimpleTestCase, TestCase, override_settings

if not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("Native sales requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import Project
from cmdop_crm.crm.apps.sales import intake_http
from cmdop_crm.crm.apps.sales.bulk_import import run
from cmdop_crm.crm.apps.sales.intake_actor import provision_intake_actor
from cmdop_crm.crm.apps.sales.intake_keys import read_keys, sign
from cmdop_crm.crm.apps.sales.models import EngineEvent, EraseRequest, IntakeBinding, Lead
from cmdop_crm.crm.apps.sales.services import configure_lead_sources

from .test_services import SalesServiceFixture

PATH = "/intake/v1/lead"
SECRET, NEXT = b"a" * 32, b"b" * 32
LEAD = {"key": "site-lead:17", "receivedAt": "2026-12-20T09:00:00+00:00", "source": "website", "form": "api_access",
        "name": "Avery Quinn", "email": "avery@example.invalid", "phone": "", "company": "Quinn Cars", "message": "Привет\nA question",
        "adConsent": None, "contactChannel": "telegram", "contactHandle": "@avery", "details": {"country": "DE", "language": "en"}}


class KeyFileTests(SimpleTestCase):
    def test_one_or_two_keys_and_nothing_malformed(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "keys"
            file.write_text(f"site-1 {'a' * 64}\n\nsite-2 {'b' * 64}\n")
            self.assertEqual(sorted(read_keys(file)), ["site-1", "site-2"])
            for wrong in ("", "site-1", f"site-1 {'a' * 63}", f"Site {'a' * 64}", f"s {'a' * 64}\ns {'b' * 64}",
                          "\n".join(f"s{n} {'a' * 64}" for n in range(3))):
                file.write_text(wrong)
                with self.subTest(wrong=wrong[:12]), self.assertRaises(ValueError):
                    read_keys(file)

    def test_the_signature_other_programs_must_reproduce(self):
        self.assertEqual(sign(bytes(32), "site-1", "1790000000", "POST", PATH, b'{"key":"a"}'),
                         "46a3e16b53bce624b4a0052caa4331a680f852bd160302e2da21618572b3f4f0")


@override_settings(ROOT_URLCONF="api.intake_urls", CRM_INTAKE_KEYS={"site-1": SECRET, "site-2": NEXT})
class LeadIntakeTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        configure_lead_sources(tenant_id=self.tenant.pk, project_id=self.project.pk, brands=[],
                               sources=[{"key": "website", "name": "Website", "sender": "arrived"}])
        place = override_settings(CRM_INTAKE_TENANT_ID=self.tenant.pk, CRM_INTAKE_PROJECT_ID=self.project.pk)
        place.enable()
        self.addCleanup(place.disable)
        self.before = Lead.objects.count()

    def post(self, body=None, *, key="site-1", secret=SECRET, at=None, path=PATH, signature=None, raw=None, **changes):
        raw = raw if raw is not None else json.dumps((body or LEAD) | changes).encode()
        at = str(int(time.time()) if at is None else at)
        return Client().post(path, raw, content_type="application/json", headers={
            "X-CRM-Key": key, "X-CRM-Time": at,
            "X-CRM-Signature": sign(secret, key, at, "POST", path, raw) if signature is None else signature})

    def answer(self, response):
        return response.status_code, response.json()["outcome"]

    def test_the_process_writes_only_to_the_project_its_role_is_bound_to(self):
        health = lambda: Client().get("/intake/v1/health").json()["ok"]
        with connection.cursor() as cursor:
            cursor.execute("SELECT session_user")
            role = cursor.fetchone()[0]
        with override_settings(CRM_INTAKE_DOOR=True):
            self.assertEqual((self.answer(self.post()), health()), ((503, "retry"), False), "bound to nothing")
            other = Project.objects.create(tenant=self.tenant, enabled=True, display_name="Elsewhere")
            bound = IntakeBinding.objects.create(role=role, project=other)
            self.assertEqual((self.answer(self.post()), health()), ((503, "retry"), False), "bound to another project")
            IntakeBinding.objects.create(role="somebody_else", project=self.project)
            self.assertEqual(self.answer(self.post()), (503, "retry"), "another role is bound to this one")
            self.assertEqual(Lead.objects.count(), self.before)
            bound.project = self.project
            bound.save()
            self.assertTrue(health())
            self.assertEqual([self.answer(self.post()) for _ in range(2)], [(201, "stored"), (200, "replay")])
            self.assertEqual(self.answer(self.post(message="Another")), (409, "conflict"))
            with override_settings(CRM_INTAKE_TENANT_ID=uuid4()):
                self.assertEqual((self.answer(self.post(key="site-1", body=LEAD | {"key": "site-lead:18"})), health()), ((503, "retry"), False))
        self.assertEqual(Lead.objects.count(), self.before + 1)

    def bind(self, project=None):
        with connection.cursor() as cursor:
            cursor.execute("SELECT session_user")
            role = cursor.fetchone()[0]
        return IntakeBinding.objects.update_or_create(role=role, defaults={"project": project or self.project})

    def erase(self, body=None, **more):
        return self.answer(self.post(raw=json.dumps({"key": LEAD["key"]} if body is None else body).encode(), path="/intake/v1/erase", **more))

    def carry_out(self, *more):
        out = io.StringIO()
        call_command("erase_requested", "--tenant", str(self.tenant.pk), "--project", str(self.project.pk), *more, stdout=out)
        return out.getvalue()

    def test_an_erase_request_waits_for_a_person_and_can_be_repeated(self):
        self.assertEqual(self.erase(), (503, "retry"), "bound to nothing")
        self.bind(Project.objects.create(tenant=self.tenant, enabled=True, display_name="Elsewhere"))
        self.assertEqual(self.erase(), (503, "retry"), "bound to another project")
        self.assertEqual(EraseRequest.objects.count(), 0)
        self.bind()
        self.post()
        self.assertEqual([self.erase(), self.erase(), self.erase({"key": "site-lead:none"})], [(202, "asked"), (200, "replay"), (202, "asked")])
        self.assertEqual(Lead.objects.get(intake_key=LEAD["key"]).name, "Avery Quinn", "nothing goes by itself")
        said = self.carry_out()
        self.assertIn("site-lead:17: 1 leads", said)
        self.assertIn("nothing was kept", said)
        self.assertNotIn("Avery", said)
        self.assertEqual(Lead.objects.get(intake_key=LEAD["key"]).name, "Avery Quinn")
        self.carry_out("--apply")
        lead = Lead.objects.get(intake_key=LEAD["key"])
        self.assertEqual((lead.name, lead.intake_email, lead.message, lead.details), ("", "", "", {}))
        self.assertEqual(sorted(EraseRequest.objects.values_list("intake_key", "outcome")), [("site-lead:17", "erased"), ("site-lead:none", "no_lead")])
        self.assertIn("nobody asked", self.carry_out("--apply"))

    def test_a_key_that_was_erased_takes_no_lead_any_more(self):
        self.bind()
        self.erase()
        with override_settings(CRM_INTAKE_DOOR=True):
            self.assertEqual(self.answer(self.post()), (200, "replay"))
        self.assertEqual(Lead.objects.count(), self.before)

    def test_an_import_leaves_out_a_key_that_was_erased(self):
        provision_intake_actor(tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.bind()
        self.erase()
        row = {"type": "lead", "source": "website", "received_at": LEAD["receivedAt"], "status": "new", "email": "avery@example.invalid"}
        done = run(tenant_id=self.tenant.pk, project_id=self.project.pk, rows=[row | {"key": LEAD["key"]}, row | {"key": "site-lead:18"}], apply=True)
        self.assertEqual((done.applied, done.counts["lead left out: its person asked to be erased"]), (True, 1))
        self.assertEqual(list(Lead.objects.filter(intake_key__startswith="site-lead:").values_list("intake_key", flat=True)), ["site-lead:18"])

    def test_an_erase_request_is_the_key_alone_and_signed(self):
        self.bind()
        self.assertEqual(self.erase(secret=NEXT), (401, "signature"))
        for wrong in ({}, [], {"key": "a b"}, {"key": 5}, {"key": "site-lead:17", "name": "x"}):
            with self.subTest(wrong=wrong):
                self.assertEqual(self.erase(wrong), (422, "invalid"))
        self.assertEqual(EraseRequest.objects.count(), 0)

    def test_many_erase_requests_at_once_stop(self):
        self.bind()
        for n in range(3):
            self.erase({"key": f"site-lead:{n}"})
        with self.assertRaisesRegex(CommandError, "3 requests at once"):
            self.carry_out("--limit", "2")

    def test_a_lead_arrives_once_with_its_event(self):
        self.assertEqual(self.answer(self.post()), (201, "stored"))
        lead = Lead.objects.get(intake_key="site-lead:17")
        self.assertEqual((lead.status, lead.message, lead.contact_channel, lead.contact_handle, lead.details, lead.admission),
                         ("new", "Привет\nA question", "telegram", "@avery", {"country": "DE", "language": "en"}, "ready"))
        self.assertEqual(self.answer(self.post(key="site-2", secret=NEXT)), (200, "replay"))
        self.assertEqual((Lead.objects.count(), EngineEvent.objects.filter(ref=str(lead.pk)).count()), (self.before + 1, 1))

    def test_a_lead_is_fixed_when_it_arrives(self):
        self.post()
        self.assertEqual(self.answer(self.post(message="Changed")), (409, "conflict"))
        self.assertEqual(Lead.objects.get(intake_key="site-lead:17").message, "Привет\nA question")

    def test_an_unknown_source_is_held_and_not_lost(self):
        self.assertEqual(self.answer(self.post(source="new-form")), (201, "stored"))
        self.assertEqual(Lead.objects.get(intake_key="site-lead:17").admission_reason, "unknown_source")

    def test_only_a_good_signature_and_clock(self):
        now = int(time.time())
        good = json.dumps(LEAD).encode()
        for name, wrong in {"none": dict(signature=""), "other secret": dict(secret=NEXT), "unknown key": dict(key="site-9"),
                            "not text": dict(signature="é"), "no time": dict(at="x"),
                            "other body": dict(raw=good + b" ", signature=sign(SECRET, "site-1", str(now), "POST", PATH, good), at=now),
                            "other path": dict(signature=sign(SECRET, "site-1", str(now), "POST", "/other", good), at=now)}.items():
            with self.subTest(name):
                self.assertEqual(self.answer(self.post(**wrong)), (401, "signature"))
        for at in (now - 400, now + 400):
            self.assertEqual(self.answer(self.post(at=at)), (401, "clock"))
        self.assertEqual(Lead.objects.count(), self.before)

    def test_the_view_opens_no_transaction_of_its_own(self):
        # Otherwise a database that is down answers 500 before the view can say "try again later".
        self.assertIn("default", intake_http.lead._non_atomic_requests)

    def test_a_long_handle_fits(self):
        self.assertEqual(self.answer(self.post(contactHandle="h" * 200)), (201, "stored"))
        self.assertEqual(self.answer(self.post(raw=json.dumps(LEAD | {"key": "site-lead:18", "contactHandle": "h" * 201}).encode())), (422, "invalid"))

    def test_wrong_content_is_named_and_kept_out(self):
        for name, wrong in {"unknown": dict(extra=1), "no key": dict(key_=1), "key": dict(key="a b"), "list": dict(details=["a"]),
                            "number": dict(details={"a": 1}), "channel": dict(contactChannel="fax"), "naive": dict(receivedAt="2026-12-20T09:00:00"),
                            "future": dict(receivedAt="2099-01-01T00:00:00+00:00"), "consent": dict(adConsent=1),
                            "text": dict(name=None), "long": dict(name="x" * 256), "source": dict(source="")}.items():
            with self.subTest(name):
                self.assertEqual(self.post(raw=json.dumps(LEAD | wrong).encode()).status_code, 422)
        for raw in (b"[]", b"{", b"\xff", b'{"key":"a1b","key":"a1b"}', b"[" * 5000):
            with self.subTest(raw=raw[:8]):
                self.assertEqual(self.post(raw=raw).status_code, 422)
        self.assertEqual(self.post(raw=b"x" * (intake_http.LIMIT + 1)).status_code, 413)
        self.assertEqual(Lead.objects.count(), self.before)

    def test_the_same_lead_twice_at_once_is_one_lead(self):
        real, calls = intake_http.record_intake, []

        def race(**values):
            calls.append(1)
            if len(calls) == 1:
                raise IntegrityError("duplicate key")
            return real(**values)
        with patch.object(intake_http, "record_intake", race):
            self.assertEqual(self.answer(self.post()), (201, "stored"))
        with patch.object(intake_http, "record_intake", side_effect=DatabaseError("down")):
            self.assertEqual(self.answer(self.post()), (503, "retry"))

    def test_the_log_names_the_key_and_nothing_of_the_person(self):
        with self.assertLogs("crm.intake", "INFO") as seen:
            self.post()
            self.post(message="Changed")
            self.post(name=None)
        said = "\n".join(seen.output)
        self.assertIn("site-lead:17", said)
        for private in ("Avery", "avery", "Quinn", "question", "@"):
            self.assertNotIn(private, said)

    def test_no_other_method_or_path_and_a_health_answer(self):
        self.assertEqual(Client().get(PATH).status_code, 405)
        for path in ("/", "/admin/", "/cfg/accounts/profile/", "/apix/crm/"):
            self.assertEqual(Client().get(path).status_code, 404)
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO crm_sales_intakebinding (role, project_id) VALUES (session_user, %s)", [self.project.pk])
        self.assertEqual(Client().get("/intake/v1/health").json(), {"ok": True})
        type(self.project).objects.filter(pk=self.project.pk).update(enabled=False)
        self.assertEqual(Client().get("/intake/v1/health").json(), {"ok": False})
        with override_settings(CRM_INTAKE_PROJECT_ID=uuid4()):
            self.assertEqual(Client().get("/intake/v1/health").json(), {"ok": False})
            self.assertEqual(self.answer(self.post()), (503, "retry"))
