"""The open mail conversation as the assistant's record: read live, under the person's mail right, with a stand-in provider."""
import json
from unittest import SkipTest
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from django.apps import apps
from django.db import connection
from django.test import TransactionTestCase, override_settings

if not apps.is_installed("cmdop_crm.crm.apps.assistant") or not apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts"):
    raise SkipTest("The open conversation needs the assistant and the mail host.")

from cmdop_crm.access.models import ProjectAccess
from cmdop_crm.communications import production_mail
from cmdop_crm.communications.models import MailGrant, ReplySource
from cmdop_crm.crm.apps.assistant.mcp import tool_names
from cmdop_crm.crm.apps.assistant.models import RunRead
from cmdop_crm.crm.apps.assistant.services import ask, issue_tool_key, read_events, read_proposal
from cmdop_crm.crm.apps.inquiry_contacts.tests.test_production_mail import GRANT, KEY, LATER, ProductionMailTests, thread, transport
from cmdop_crm.crm.apps.inquiry_contacts.workspace import add_thread_sender, sender_tag

from .test_runs import SCRIPTED

URL = "/apix/crm/assistant/mcp/"


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED, CRM_NYLAS_API_KEY=KEY)
class ThreadTests(TransactionTestCase):  # real commits: the provider must be asked with no transaction open
    bind, poll = ProductionMailTests.bind, ProductionMailTests.poll

    def setUp(self):
        ProductionMailTests.setUp(self)
        ProjectAccess.objects.filter(pk=self.access.pk).update(assistant_use=True, directory_create=True, channel_change=True)
        self.bind()
        self.poll([thread("a1", sender=("Ann Lee", "ann@example.invalid")), thread("b2", sender=("Bob", "bob@example.invalid"))])
        self.source, self.other = (ReplySource.objects.get(occurrence_ref=t).pk for t in ("a1", "b2"))
        self.scope = dict(actor_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.status, self.during, self.asked = 200, lambda: None, 0
        self.enterContext(patch.object(production_mail, "tls_transport", transport(self.provider)))

    def provider(self, request):
        self.asked += 1
        self.in_transaction = self.open_transaction
        return httpx.Response(self.status, json={"data": [
            {"id": "m1", "grant_id": GRANT, "thread_id": request.url.params["thread_id"], "date": LATER, "body": "<b>Is it free?</b>",
             "from": [{"name": "Ann Lee", "email": "ann@example.invalid"}]}]})

    open_transaction = False

    def run_with(self, source, question="Answer this"):
        run = ask(**self.scope, thread_id=None, question=question, command_id=uuid4(), focus=("thread", source))
        return run, issue_tool_key(run.id)

    def call(self, key, name, arguments=None):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}
        response = self.client.post(URL, json.dumps(body), content_type="application/json", HTTP_HOST="localhost",
                                    HTTP_AUTHORIZATION=f"Bearer {key}")
        result = response.json()["result"]
        text = result["content"][0]["text"]
        return result["isError"], text if result["isError"] else json.loads(text)

    def test_the_open_conversation_is_read_as_plain_text_with_no_transaction_open(self):
        from cmdop_crm.crm.apps.inquiry_contacts import live
        real = live.async_to_sync

        def watched(work):
            self.open_transaction = connection.in_atomic_block
            return real(work)
        run, key = self.run_with(self.source)
        with patch.object(live, "async_to_sync", watched):
            error, body = self.call(key, "read_focus")
        self.assertFalse(error, body)
        self.assertEqual((body["focus"], body["record"]["subject"], body["record"]["messages"][0]["text"]), ("thread", "Subject a1", "Is it free?"))
        self.assertEqual(body["record"]["with"], {"name": "Ann Lee", "email": "ann@example.invalid", "contact_id": None})
        self.assertFalse(self.in_transaction)
        self.assertEqual(list(RunRead.objects.values_list("kind", "record_id", "contacts")), [("thread", self.source, [])])
        error, body = self.call(key, "propose_thread_reply", {"thread_id": str(self.source), "text": "Yes."})
        view = read_proposal(**self.scope, proposal_id=UUID(body["proposal"]))
        self.assertEqual((view.target_kind, view.target_id, view.payload["mixed"], view.payload["do_not_contact"]),
                         ("thread", self.source, False, "unknown"))
        self.assertIn("propose_thread_reply", tool_names())

    def test_another_conversation_needs_the_persons_yes_and_names_its_subject(self):
        run, key = self.run_with(self.source)
        self.assertEqual(self.call(key, "read_thread", {"thread_id": str(self.other)}),
                         (True, "The person is asked whether you may read this. The turn ends here."))
        self.assertEqual(self.asked, 0, "the provider is not asked before the person")
        self.assertEqual(read_events(**self.scope, run_id=run.id, after=0).events[0].data["title"], "read the conversation Subject b2")

    def test_the_known_sender_is_in_reach(self):
        contact = add_thread_sender(user_id=self.user.pk, tenant_id=self.tenant.pk, project_id=self.project.pk, source_id=self.source,
                                    command_id=uuid4(), expected_sender=sender_tag(self.source, "Ann Lee", "ann@example.invalid"))["contactId"]
        _, key = self.run_with(self.source)
        self.assertEqual(self.call(key, "read_contact", {"contact_id": contact})[1]["name"], "Ann Lee")
        run = ask(**self.scope, thread_id=None, question="Their mail?", command_id=uuid4(), focus=("contact", UUID(contact)))
        key = issue_tool_key(run.id)
        self.assertFalse(self.call(key, "read_thread", {"thread_id": str(self.source)})[0])
        self.assertTrue(self.call(key, "read_thread", {"thread_id": str(self.other)})[0])

    def test_a_right_taken_away_and_a_silent_provider_give_no_text(self):
        _, key = self.run_with(self.source)
        self.status = 429
        self.assertIn("does not answer now", self.call(key, "read_focus")[1])
        self.status = 200
        with override_settings(CRM_NYLAS_API_KEY=None):
            self.assertIn("does not answer now", self.call(key, "read_focus")[1])
        MailGrant.objects.all().update(read=False, prepare=False, review=False, send=False, receipt_read=False)
        before = self.asked
        self.assertEqual(self.call(key, "read_focus"), (True, "Not available."))
        self.assertEqual(self.asked, before)
