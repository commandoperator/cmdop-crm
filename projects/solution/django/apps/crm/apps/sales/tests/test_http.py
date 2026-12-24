"""Real bearer-token HTTP contract for native Leads and Deals."""
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from unittest import SkipTest

if not apps.is_installed("apps.crm.apps.sales"):
    raise SkipTest("Native sales HTTP requires its registered PostgreSQL profile.")

from api.production_web_urls import sales_patterns
from apps.access.models import ProjectAccess
from apps.crm.apps.sales.models import Deal, FieldChange, Lead, StageChange

from apps.crm.apps.contacts.services import CommandConflict
from apps.crm.apps.sales.services import record_intake

from .test_services import SalesServiceFixture


class SalesHTTPTests(SalesServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.token = str(AccessToken.for_user(self.user))
        self.lead_id, _ = self.intake()

    def url(self, tail, project=None):
        return f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}/sales/{tail}"

    def call(self, tail, method="get", body=None, project=None, token=True):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {self.token}"} if token else {}
        kwargs = dict(HTTP_HOST="localhost", **headers)
        if body is not None:
            kwargs.update(data=json.dumps(body), content_type="application/json")
        response = getattr(self.client, method)(self.url(tail, project), **kwargs)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(set(response["Cache-Control"].split(", ")), {"private", "no-store"})
        return response

    def convert_http(self):
        body = {"commandId": str(uuid4()), "expectedVersion": 1, "contactId": str(self.person.contact_id),
                "pipeline": "buyers", "evidence": "Inquiry received via the website form", "followUpOn": "2026-12-11"}
        return self.call(f"leads/{self.lead_id}/convert/", "post", body)

    def test_access_and_the_lead_queue(self):
        access = self.call("access/").json()
        revision = access.pop("accessRevision")
        self.assertEqual(access, {"read": True, "change": True, "final": False, "viewerId": str(self.user.pk),
                                  "tenantId": str(self.tenant.pk), "projectId": str(self.project.pk)})
        self.assertRegex(revision, r"^[0-9a-f]{64}$")
        self.assertEqual(self.call("access/").json()["accessRevision"], revision)
        ProjectAccess.objects.filter(project=self.project).update(sales_change=False)
        self.assertNotEqual(self.call("access/").json()["accessRevision"], revision)
        ProjectAccess.objects.filter(project=self.project).update(sales_change=True)
        page = self.call("leads/?limit=10")
        self.assertEqual(page.status_code, 200, page.content)
        lead = page.json()["leads"][0]
        self.assertEqual((lead["id"], lead["status"], lead["intakeEmail"], lead["version"]),
                         (str(self.lead_id), "new", "morgan@example.invalid", 1))
        self.assertIsNone(page.json()["nextCursor"])
        detail = self.call(f"leads/{self.lead_id}/").json()
        self.assertEqual((detail["message"], detail["lead"]["contactId"]), ("Viewing next week?", None))
        self.assertEqual(self.call("leads/?status=spam").json()["leads"], [])
        self.assertEqual(self.call("leads/?status=other").status_code, 400)
        self.assertEqual(self.call("leads/?limit=1&limit=2").status_code, 400)
        self.assertEqual(self.call("leads/?unexpected=1").status_code, 400)

    def test_a_prepared_answer_is_on_one_lead_and_never_in_a_list(self):
        plain = self.call(f"leads/{self.lead_id}/").json()
        self.assertEqual([plain[k] for k in ("replySubject", "replyText", "replyAuthor", "replyPreparedAt")], ["", "", "", None])
        Lead.objects.filter(pk=self.lead_id).update(reply_text="Private words", reply_author="AI assistant")
        self.assertEqual(self.call(f"leads/{self.lead_id}/").json()["replyText"], "Private words")
        self.assertNotIn("Private words", self.call("leads/").content.decode())
        self.assertEqual(self.call(f"leads/{self.lead_id}/", project=self.sibling).status_code, 403)

    def test_a_person_who_asked_not_to_be_contacted_is_named_on_each_of_their_leads(self):
        from apps.crm.apps.contacts.models import Contact, ContactRestriction
        from apps.crm.apps.contacts.restrictions import observe_restriction
        from apps.crm.apps.sales.bulk_import import run
        from apps.crm.apps.sales.intake_actor import provision_intake_actor
        said = lambda lead: self.call(f"leads/{lead}/").json()["doNotContact"]
        place = dict(tenant_id=self.tenant.pk, project_id=self.project.pk)
        provision_intake_actor(**place)
        self.assertTrue(run(**place, apply=True, rows=[{"type": "contact", "source": "s", "id": "1", "name": "Avery Quinn",
                                                       "emails": ["quiet@example.invalid"], "phones": ["+12025550147"]}]).applied)
        person = Contact.objects.get(name="Avery Quinn").pk
        new = lambda key, **values: record_intake(**place, intake_key=key, received_at=timezone.now(), name="Someone", **values)[0]
        by_mail, by_phone = new("q-1", email="Quiet@EXAMPLE.invalid"), new("q-2", phone="+1 202 555 0147")
        other = new("q-3", email="other@example.invalid")
        self.assertEqual([said(x) for x in (by_mail, by_phone, other)], [False] * 3)
        observe_restriction(tenant_id=self.tenant.pk, contact_id=person, flag="followup", position=1, value=True)
        self.assertFalse(said(by_mail))
        observe_restriction(tenant_id=self.tenant.pk, contact_id=person, flag="contact", position=1, value=True)
        self.assertEqual([said(x) for x in (by_mail, by_phone, other)], [True, True, False])
        self.assertTrue(ContactRestriction.objects.filter(contact_id=person, blocked=True).exists())

    def test_the_wanted_channel_and_the_forms_other_answers(self):
        plain = self.call(f"leads/{self.lead_id}/").json()
        self.assertEqual((plain["contactChannel"], plain["contactHandle"], plain["details"]), ("", "", {}))
        place = dict(tenant_id=self.tenant.pk, project_id=self.project.pk, intake_key="channel-1", received_at=timezone.now(),
                     name="Sample", email="sample@example.invalid", contact_channel="telegram", contact_handle="@sample")
        lead_id, outcome = record_intake(**place, details={"country": "DE", "website": " ", "segment": "dealer"})
        found = self.call(f"leads/{lead_id}/").json()
        self.assertEqual((outcome, found["contactChannel"], found["contactHandle"], found["details"]),
                         ("applied", "telegram", "@sample", {"country": "DE", "segment": "dealer"}))
        self.assertEqual(record_intake(**place, details={"segment": "dealer", "country": "DE"})[1], "replay")
        with self.assertRaises(CommandConflict):
            record_intake(**place, details={"country": "FR"})
        for change in ({"contact_channel": "fax"}, {"details": {"Bad key": "x"}}, {"details": {"country": 1}},
                       {"details": ["x"]}, {"details": {f"k{n}": "x" for n in range(21)}}):
            with self.assertRaises(ValueError, msg=change):
                record_intake(**{**place, "intake_key": "channel-2", **change})

    def test_status_change_and_its_conflicts(self):
        key = str(uuid4())
        body = {"commandId": key, "expectedVersion": 1, "status": "not_now"}
        ok = self.call(f"leads/{self.lead_id}/status/", "post", body)
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json(), {"id": str(self.lead_id), "status": "not_now", "version": 2, "dealId": None})
        self.assertEqual(self.call(f"leads/{self.lead_id}/status/", "post", body).json(), ok.json())
        self.assertEqual(self.call(f"leads/{self.lead_id}/status/", "post", body | {"status": "spam"}).status_code, 409)
        stale = self.call(f"leads/{self.lead_id}/status/", "post", body | {"commandId": str(uuid4())})
        self.assertEqual((stale.status_code, stale.json()["detail"]), (409, "Record changed; reload before editing."))
        self.assertEqual(self.call(f"leads/{self.lead_id}/status/", "post", body | {"extra": 1}).status_code, 400)
        self.assertEqual(self.call(f"leads/{self.lead_id}/status/", "post",
                                   body | {"expectedVersion": "2"}).status_code, 400)
        self.assertEqual(self.call(f"leads/{self.lead_id}/status/", "post",
                                   body | {"status": "converted"}).status_code, 400)

    def production(self, marks, convert=False, moves=False):
        """The production routes of a deployment with Sales, with or without its writes."""
        with patch("api.production_web_urls.current", return_value=SimpleNamespace(lead_marks=marks, lead_convert=convert, deal_moves=moves)):
            return override_settings(ROOT_URLCONF=tuple(sales_patterns()))

    def test_production_lets_a_person_mark_a_lead_and_nothing_else(self):
        path, body = f"leads/{self.lead_id}/status/", {"commandId": str(uuid4()), "expectedVersion": 1, "status": "contacted"}
        with self.production(marks=True):
            for status in ("qualified", "converted", "other"):
                self.assertEqual(self.call(path, "post", body | {"status": status}).status_code, 400, status)
            for method in ("get", "put", "patch", "delete"):
                self.assertEqual(self.call(path, method).status_code, 405, method)
            self.assertEqual(self.call(path, "post", body, token=False).status_code, 401)
            done = self.call(path, "post", body)
            self.assertEqual((done.status_code, done.json()["status"], done.json()["version"]), (200, "contacted", 2))
            self.assertEqual(self.call(path, "post", body).json(), done.json())
            self.assertEqual(FieldChange.objects.filter(lead_id=self.lead_id).count(), 1)
            change = FieldChange.objects.get(lead_id=self.lead_id)
            self.assertEqual((change.actor_id, change.changes["status"]), (self.user.pk, ["new", "contacted"]))
            spam = self.call(path, "post", {"commandId": str(uuid4()), "expectedVersion": 2, "status": "spam"}).json()
            self.assertEqual((self.call("leads/").json()["leads"], [r["id"] for r in self.call("leads/?status=spam").json()["leads"]]),
                             ([], [str(self.lead_id)]))
            back = self.call(path, "post", {"commandId": str(uuid4()), "expectedVersion": spam["version"], "status": "new"}).json()
            self.assertEqual((back["status"], back["version"]), ("new", 4))
            self.assertEqual([r["id"] for r in self.call("leads/").json()["leads"]], [str(self.lead_id)])
            again = body | {"commandId": str(uuid4()), "expectedVersion": 4}
            unknown = self.call(f"leads/{uuid4()}/status/", "post", again)
            ProjectAccess.objects.filter(project=self.project).update(sales_change=False)
            refused = self.call(path, "post", again)
            self.assertEqual((refused.status_code, refused.content), (unknown.status_code, unknown.content))
            self.assertEqual(refused.status_code, 403)
            for tail in ("convert/", "attach/", "convert/undo/"):
                self.assertEqual(self.client.post(self.url(f"leads/{self.lead_id}/{tail}"), HTTP_HOST="localhost").status_code, 404)
        with self.production(marks=False):
            self.assertEqual(self.client.post(self.url(path), HTTP_HOST="localhost").status_code, 404)

    def test_production_joins_an_open_deal_with_the_switch_of_converting(self):
        body = {"commandId": str(uuid4()), "expectedVersion": 1, "contactId": str(uuid4()), "dealId": str(uuid4())}
        with self.production(marks=True, convert=True):
            path = f"leads/{self.lead_id}/attach/"
            self.assertEqual(self.call(path, "post", body).status_code, 403)  # nobody's deal
            self.assertEqual(self.call(path, "post", body | {"extra": 1}).status_code, 400)
            self.assertEqual(self.call(path, "post", {k: v for k, v in body.items() if k != "dealId"}).status_code, 400)
            self.assertEqual(self.call(path).status_code, 405)

    def test_production_converts_and_takes_back_only_with_its_switch_and_moves_no_deal(self):
        with self.production(marks=True, convert=True):
            done = self.convert_http()
            self.assertEqual((done.status_code, done.json()["status"]), (200, "converted"), done.content)
            deal = done.json()["dealId"]
            for tail in ("stage/", "stage-changes/1/undo/", "follow-up/"):
                self.assertEqual(self.client.post(self.url(f"deals/{deal}/{tail}"), HTTP_HOST="localhost").status_code, 404, tail)
            path, body = f"leads/{self.lead_id}/convert/undo/", {"commandId": str(uuid4()), "expectedVersion": 2}
            self.assertEqual(self.call(path, "post", body, token=False).status_code, 401)
            self.assertEqual(self.call(path).status_code, 405)
            self.assertEqual(self.call(path, "post", body).json()["status"], "new")

    def test_production_moves_closes_dates_and_undoes_a_deal_only_with_its_switch(self):
        self.sales(self.project, change=True, final=True)
        with self.production(marks=True, convert=True, moves=True):
            deal = self.convert_http().json()["dealId"]
            Deal.objects.get(pk=deal).pipeline.stages.create(key="closed", name="Closed", outcome="won", position=9)
            command = lambda version, **more: {"commandId": str(uuid4()), "expectedVersion": version, **more}  # noqa: E731
            won = self.call(f"deals/{deal}/stage/", "post", command(1, stage="closed", evidence="Signed", confirmFinal=True))
            self.assertEqual((won.status_code, won.json()["outcome"]), (200, "won"), won.content)
            change = self.call(f"deals/{deal}/").json()["history"][0]["id"]
            back = self.call(f"deals/{deal}/stage-changes/{change}/undo/", "post", command(2, evidence="Not signed", confirmFinal=True))
            self.assertEqual((back.status_code, back.json()["stage"]), (200, "new"), back.content)
            dated = self.call(f"deals/{deal}/follow-up/", "put", command(3, on="2026-12-30"))
            self.assertEqual((dated.status_code, dated.json()["nextFollowUpOn"]), (200, "2026-12-30"))
            for tail, method in (("stage/", "put"), ("follow-up/", "post"), (f"stage-changes/{change}/undo/", "put")):
                self.assertEqual(self.call(f"deals/{deal}/{tail}", method, command(4)).status_code, 405, tail)

    def test_convert_board_deal_and_stage_flow(self):
        converted = self.convert_http()
        self.assertEqual(converted.status_code, 200, converted.content)
        deal_id = converted.json()["dealId"]
        board = self.call("board/?pipeline=buyers").json()
        self.assertEqual(board["pipeline"], "buyers")
        self.assertEqual([p["key"] for p in board["pipelines"]], ["buyers", "sellers"])
        first = board["stages"][0]
        self.assertEqual((first["key"], first["count"], first["withBudget"], first["truncated"]), ("new", 1, 0, False))
        self.assertEqual(first["deals"][0]["id"], deal_id)
        self.assertEqual(self.call("board/?pipeline=unknown").status_code, 403)
        move = {"commandId": str(uuid4()), "expectedVersion": 1, "stage": "viewing",
                "evidence": "Booked two viewings by phone"}
        moved = self.call(f"deals/{deal_id}/stage/", "post", move)
        self.assertEqual((moved.status_code, moved.json()["stage"], moved.json()["version"]), (200, "viewing", 2))
        self.assertEqual(self.call(f"deals/{deal_id}/stage/", "post", move | {"commandId": str(uuid4())}).status_code, 409)
        detail = self.call(f"deals/{deal_id}/").json()
        self.assertEqual(detail["participants"], [{"contactId": str(self.person.contact_id), "name": "Dakota Reyes",
                                                   "role": "client"}])
        self.assertEqual([(h["fromStage"], h["toStage"]) for h in detail["history"]], [("new", "viewing")])
        self.assertEqual(detail["leadIds"], [str(self.lead_id)])
        change = StageChange.objects.get(deal_id=deal_id)
        undo = {"commandId": str(uuid4()), "expectedVersion": 2, "evidence": "Moved by mistake"}
        undone = self.call(f"deals/{deal_id}/stage-changes/{change.pk}/undo/", "post", undo)
        self.assertEqual((undone.status_code, undone.json()["stage"]), (200, "new"))
        follow = self.call(f"deals/{deal_id}/follow-up/", "put",
                           {"commandId": str(uuid4()), "expectedVersion": 3, "on": None})
        self.assertEqual((follow.status_code, follow.json()["nextFollowUpOn"]), (200, None))

    def test_a_conversion_is_taken_back_over_http(self):
        converted = self.convert_http().json()
        path, body = f"leads/{self.lead_id}/convert/undo/", {"commandId": str(uuid4()), "expectedVersion": converted["version"]}
        self.assertEqual(self.call(path, "post", body | {"extra": 1}).status_code, 400)
        self.assertEqual(self.call(path, "post", body, project=self.sibling).status_code, 403)
        back = self.call(path, "post", body)
        self.assertEqual((back.status_code, back.json()["status"], back.json()["dealId"]), (200, "new", None), back.content)
        self.assertEqual(self.call(f"deals/{converted['dealId']}/").status_code, 403)
        self.assertEqual([r["id"] for r in self.call("leads/").json()["leads"]], [str(self.lead_id)])

    def test_final_stage_needs_confirmation_over_http(self):
        deal_id = self.convert_http().json()["dealId"]
        Deal.objects.get(pk=deal_id).pipeline.stages.create(key="closed", name="Closed", outcome="won", position=9)
        body = {"commandId": str(uuid4()), "expectedVersion": 1, "stage": "closed", "evidence": "Contract signed"}
        refused = self.call(f"deals/{deal_id}/stage/", "post", body)
        self.assertEqual((refused.status_code, refused.json()["detail"]),
                         (409, "A final stage needs an explicit confirmation."))
        self.assertEqual(self.call(f"deals/{deal_id}/stage/", "post",
                                   body | {"commandId": str(uuid4()), "confirmFinal": True}).status_code, 403)

    def test_outside_the_grant_is_one_answer(self):
        deal_id = self.convert_http().json()["dealId"]
        for tail in ("access/", "leads/", f"leads/{self.lead_id}/", "board/", f"deals/{deal_id}/"):
            with self.subTest(tail=tail):
                self.assertEqual(self.call(tail, project=self.sibling).status_code, 403)
                self.assertEqual(self.call(tail, token=False).status_code, 401)
        self.sales(self.project, read=False)
        self.assertEqual(self.call("leads/").status_code, 403)
        self.assertEqual(self.call(f"deals/{deal_id}/").status_code, 403)
