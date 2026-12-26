"""CRM's MCP server for a run, with the run's key as the only scope. A scripted client, no CLI."""
import json
from unittest import SkipTest
from uuid import UUID, uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.assistant") or not apps.is_installed("cmdop_crm.crm.apps.sales"):
    raise SkipTest("The assistant requires its registered PostgreSQL profile.")

from cmdop_crm.access.models import Membership
from cmdop_crm.access.sales import set_sales_access
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.contacts.models import ContactRestriction
from cmdop_crm.crm.apps.contacts.restrictions import observe_restriction
from cmdop_crm.crm.apps.assistant.mcp import tool_names
from cmdop_crm.crm.apps.assistant.models import Run
from cmdop_crm.crm.apps.assistant.services import (
    PROPOSAL_LIMIT, decide, issue_tool_key, read_events, read_proposal, record, run_input, use_approval,
)
from cmdop_crm.crm.apps.assistant.events import Event
from cmdop_crm.crm.apps.assistant.tools import TITLES
from cmdop_crm.crm.apps.sales.models import DealParticipant
from cmdop_crm.crm.apps.sales.tests.test_models import SalesFixture

from .test_runs import SCRIPTED, AssistantFixture

URL = "/apix/crm/assistant/mcp/"
MAIL = apps.is_installed("cmdop_crm.crm.apps.inquiry_contacts")


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class McpTests(AssistantFixture, SalesFixture, TestCase):
    def setUp(self):
        super().setUp()
        set_sales_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=True)
        self.contact = self.person.contact_id
        self.the_deal = self.deal()
        # The open record is Dakota's contact, and the deal is Dakota's: both are in reach without a question.
        DealParticipant.objects.create(project=self.project, deal=self.the_deal, contact_binding=self.person, role="client")
        self.run = self.ask(focus=("contact", self.contact))
        self.key = issue_tool_key(self.run.id)

    def rpc(self, method, params=None, key=None, message_id=1, client=None, **headers):
        body = {"jsonrpc": "2.0", "method": method, **({"id": message_id} if message_id is not None else {}),
                **({"params": params} if params is not None else {})}
        auth = {"HTTP_AUTHORIZATION": f"Bearer {key or self.key}"} if key != "" else {}
        return (client or self.client).post(URL, data=json.dumps(body), content_type="application/json",
                                            HTTP_HOST="localhost", **auth, **headers)

    def call(self, name, arguments=None, **kwargs):
        response = self.rpc("tools/call", {"name": name, "arguments": arguments or {}}, **kwargs)
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["result"]
        text = result["content"][0]["text"]
        return result["isError"], (text if result["isError"] else json.loads(text))

    def test_handshake_listing_and_names_match_the_runner(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "test", "version": "0"}})
        self.assertEqual(init.status_code, 200)
        self.assertEqual(init.json()["result"]["protocolVersion"], "2025-06-18")
        self.assertNotIn("logging", init.json()["result"]["capabilities"])
        self.assertEqual(self.rpc("notifications/initialized", message_id=None).status_code, 202)
        self.assertEqual(self.rpc("ping").json()["result"], {})
        tools = self.rpc("tools/list").json()["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], [
            "read_focus", "read_obligations", "read_contact", "read_deal", "read_lead",
            *(["read_thread"] if MAIL else []), "propose_lead_reply", *(["propose_thread_reply"] if MAIL else []), "propose_reply_draft",
            "propose_follow_up_date", "propose_stage_move", "propose_note"])
        for tool in tools:
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
        for name in tool_names():
            self.assertIn(f"mcp__crm__{name}", TITLES)
        self.assertEqual(self.rpc("resources/list").json()["error"]["code"], -32601)

    def test_reads(self):
        error, contact = self.call("read_contact", {"contact_id": str(self.contact)})
        self.assertFalse(error, contact)
        self.assertEqual((contact["id"], contact["name"]), (str(self.contact), "Dakota Reyes"))
        self.assertEqual(set(contact["restrictions"]), {"do_not_contact", "do_not_follow_up"})
        error, deal = self.call("read_deal", {"deal_id": str(self.the_deal.pk)})
        self.assertFalse(error, deal)
        self.assertEqual((deal["name"], deal["stage"]), ("Dakota Reyes · plot", "new"))
        record(self.run.id, [Event("done", {"state": "answered"})])
        error, owed = self.call("read_obligations", key=issue_tool_key(self.ask("What do I owe?").id))
        self.assertFalse(error, owed)
        self.assertEqual(set(owed), {"today", "sources", "items"})

    def test_scope_comes_only_from_the_key(self):
        elsewhere = self.elsewhere.contact_id
        refusals = [
            ("read_contact", {"contact_id": str(elsewhere)}),
            ("read_contact", {"contact_id": str(uuid4())}),
            ("read_contact", {"contact_id": "not-a-uuid"}),
            ("read_contact", {"contact_id": str(self.contact).upper() + "x"}),
            ("read_contact", {"contact_id": str(self.contact), "project_id": str(self.sibling.pk)}),
            ("read_contact", {}),
            ("read_deal", {"deal_id": str(self.deal(tenant=self.tenant, project=self.sibling,
                                                    pipeline=self.other_buyers, stage=self.other_new).pk)}),
            ("write_anything", {}),
        ]
        for name, arguments in refusals:
            with self.subTest(name=name, arguments=sorted(arguments)):
                self.assertEqual(self.call(name, arguments), (True, "Not available."))
        set_sales_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=False)
        self.assertEqual(self.call("read_deal", {"deal_id": str(self.the_deal.pk)}), (True, "Not available."))
        self.assertFalse(self.call("read_contact", {"contact_id": str(self.contact)})[0])

    def test_the_key_lives_with_its_running_run(self):
        for key in ("", "wrong" * 8, None):
            with self.subTest(key=key):
                response = self.rpc("tools/list", key=key) if key is not None else self.client.post(
                    URL, data="{}", content_type="application/json", HTTP_HOST="localhost",
                    HTTP_AUTHORIZATION=f"Basic {self.key}")
                self.assertEqual(response.status_code, 401)
        self.assertEqual(self.client.get(URL, HTTP_HOST="localhost").status_code, 405)
        self.allow(self.project, use=False)
        self.assertEqual(self.rpc("tools/list").status_code, 401)
        self.allow(self.project)
        self.assertEqual(self.rpc("tools/list").status_code, 200)
        record(self.run.id, [Event("done", {"state": "answered"})])
        self.assertEqual(Run.objects.get(pk=self.run.id).tool_key_digest, "")
        self.assertEqual(self.rpc("tools/list").status_code, 401)
        self.assertIsNone(issue_tool_key(self.run.id))
        follow = self.ask("Next?", thread=self.run.thread_id)
        fresh = issue_tool_key(follow.id)
        self.assertNotEqual(fresh, self.key)
        self.assertEqual(self.rpc("tools/list", key=fresh).status_code, 200)
        self.assertEqual(issue_tool_key(follow.id) != fresh, True)
        self.assertEqual(self.rpc("tools/list", key=fresh).status_code, 401, "a reissued key replaces the old one")

    def test_protocol_refusals_and_real_client_conditions(self):
        self.assertEqual(self.client.post(URL, data="[]", content_type="application/json", HTTP_HOST="localhost",
                                          HTTP_AUTHORIZATION=f"Bearer {self.key}").status_code, 400)
        self.assertEqual(self.client.post(URL, data="{", content_type="application/json", HTTP_HOST="localhost",
                                          HTTP_AUTHORIZATION=f"Bearer {self.key}").status_code, 400)
        big = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"x": "y" * 70_000}})
        self.assertEqual(self.client.post(URL, data=big, content_type="application/json", HTTP_HOST="localhost",
                                          HTTP_AUTHORIZATION=f"Bearer {self.key}").status_code, 413)
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(self.rpc("ping", client=strict).status_code, 200, "no CSRF cookie on a key-only endpoint")
        agent = self.rpc("tools/list", HTTP_USER_AGENT="claude-cli/2.1.332 (external, sdk-cli) Claude-User")
        self.assertEqual(agent.status_code, 200, "the AI agent policy (allow) leaves the runner's client alone")


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class ProposalTests(McpTests):
    """Proposal tools and the focus; inherits the fixture, not the tests above (they are skipped here)."""

    test_handshake_listing_and_names_match_the_runner = test_reads = None
    test_scope_comes_only_from_the_key = test_the_key_lives_with_its_running_run = None
    test_protocol_refusals_and_real_client_conditions = None

    def proposals(self, run=None):
        return [e for e in read_events(**self.scope, run_id=(run or self.run).id, after=0).events
                if e.kind == "proposal"]

    def test_each_proposal_is_stored_logged_and_applies_nothing(self):
        version = self.the_deal.version
        calls = [
            ("propose_reply_draft", {"contact_id": str(self.contact), "text": "Viewing on Friday at 10?"}),
            ("propose_follow_up_date", {"deal_id": str(self.the_deal.pk), "on": "2026-12-11"}),
            ("propose_stage_move", {"deal_id": str(self.the_deal.pk), "stage": "viewing",
                                    "evidence": "Asked for a viewing by email"}),
            ("propose_note", {"target": "contact", "target_id": str(self.contact), "text": "Prefers mornings"}),
        ]
        ids = []
        for name, arguments in calls:
            with self.subTest(name=name):
                error, body = self.call(name, arguments)
                self.assertFalse(error, body)
                ids.append(body["proposal"])
        events = self.proposals()
        self.assertEqual([e.data["id"] for e in events], ids)
        self.assertEqual([e.data["kind"] for e in events], ["reply_draft", "follow_up_date", "stage_move", "note"])
        self.the_deal.refresh_from_db()
        self.assertEqual((self.the_deal.stage.key, self.the_deal.version, self.the_deal.next_follow_up_on),
                         ("new", version, None), "nothing applied")
        stage = read_proposal(**self.scope, proposal_id=UUID(ids[2]))
        self.assertEqual((stage.kind, stage.target_kind, stage.payload["stage"], stage.payload["version"]),
                         ("stage_move", "deal", "viewing", version))
        draft = read_proposal(**self.scope, proposal_id=UUID(ids[0]))
        self.assertEqual(draft.payload, {"text": "Viewing on Friday at 10?", "do_not_contact": "unknown", "mixed": False,
                                         "sources": [{"kind": "contact", "id": str(self.contact)}]})
        self.assertEqual([e.data["mixed"] for e in events], [False] * 4)

    def test_proposals_are_refused_outside_the_rules(self):
        observe_restriction(tenant_id=self.tenant.pk, contact_id=self.contact, flag=ContactRestriction.Flag.CONTACT,
                            position=1, value=True)
        error, text = self.call("propose_reply_draft", {"contact_id": str(self.contact), "text": "Hello"})
        self.assertEqual((error, text), (True, "This contact may not be contacted, so no reply is drafted."))
        for name, arguments in (
                ("propose_stage_move", {"deal_id": str(self.the_deal.pk), "stage": "new", "evidence": "same stage"}),
                ("propose_stage_move", {"deal_id": str(self.the_deal.pk), "stage": "listed", "evidence": "x"}),
                ("propose_follow_up_date", {"deal_id": str(self.the_deal.pk), "on": "11/12/2026"}),
                ("propose_note", {"target": "lead", "target_id": str(self.contact), "text": "x"}),
                ("propose_note", {"target": "contact", "target_id": str(self.elsewhere.contact_id), "text": "x"}),
                ("propose_note", {"target": "contact", "target_id": str(self.contact), "text": "   "})):
            with self.subTest(name=name, arguments=sorted(arguments.items())):
                self.assertEqual(self.call(name, arguments), (True, "Not available."))
        for _ in range(PROPOSAL_LIMIT):
            self.assertFalse(self.call("propose_note", {"target": "deal", "target_id": str(self.the_deal.pk),
                                                        "text": "Call back"})[0])
        self.assertEqual(self.call("propose_note", {"target": "deal", "target_id": str(self.the_deal.pk),
                                                    "text": "One more"}),
                         (True, "No more proposals in this answer."))
        self.assertEqual(len(self.proposals()), PROPOSAL_LIMIT)

    def test_a_follow_up_is_not_suggested_when_a_participant_may_not_be_followed_up(self):
        error, body = self.call("propose_follow_up_date", {"deal_id": str(self.the_deal.pk), "on": "2026-12-11"})
        self.assertFalse(error, body)
        self.assertEqual(read_proposal(**self.scope, proposal_id=UUID(body["proposal"])).payload["do_not_follow_up"],
                         "unknown")
        observe_restriction(tenant_id=self.tenant.pk, contact_id=self.contact,
                            flag=ContactRestriction.Flag.FOLLOW_UP, position=1, value=True)
        self.assertEqual(self.call("propose_follow_up_date", {"deal_id": str(self.the_deal.pk), "on": "2026-12-11"}),
                         (True, "A participant may not be followed up, so no follow-up date is suggested."))

    def test_focus_over_http(self):
        url = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/assistant/threads/"
        record(self.run.id, [Event("done", {"state": "answered"})])
        body = {"commandId": str(uuid4()), "question": "And this one?", "focus": {"kind": "contact",
                                                                                  "id": str(self.contact)}}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, data=json.dumps(body), content_type="application/json",
                                        HTTP_HOST="localhost",
                                        HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(run_input(UUID(response.json()["id"])).focus_kind, "contact")
        bad = dict(body, commandId=str(uuid4()), focus={"kind": "company", "id": str(self.contact)})
        self.assertEqual(self.client.post(url, data=json.dumps(bad), content_type="application/json",
                                          HTTP_HOST="localhost",
                                          HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}").status_code,
                         400)

    def test_focus_is_read_under_the_persons_grants(self):
        record(self.run.id, [Event("done", {"state": "answered"})])
        blank = self.ask("Hello")
        self.assertEqual(self.call("read_focus", key=issue_tool_key(blank.id)), (False, {"focus": None}))
        record(blank.id, [Event("done", {"state": "answered"})])
        with self.assertRaises(ValueError):
            self.ask("Bad focus", focus=("company", uuid4()))
        run = self.ask("What next with this deal?", thread=self.run.thread_id, focus=("deal", self.the_deal.pk))
        self.assertEqual(run_input(run.id).focus_kind, "deal")
        key = issue_tool_key(run.id)
        error, body = self.call("read_focus", key=key)
        self.assertEqual((error, body["focus"], body["record"]["name"]), (False, "deal", "Dakota Reyes · plot"))
        set_sales_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=False)
        self.assertEqual(self.call("read_focus", key=key), (True, "Not available."))

    def test_proposal_read_is_the_owners_and_approval_is_used_once(self):
        _, body = self.call("propose_note", {"target": "contact", "target_id": str(self.contact), "text": "Hi"})
        proposal = UUID(body["proposal"])
        colleague = get_user_model().objects.create_user(email="colleague@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=colleague, enabled=True)
        self.allow(self.project, user=colleague)
        with self.assertRaises(AccessUnavailable):
            read_proposal(**self.scope | {"actor_id": colleague.pk}, proposal_id=proposal)
        url = f"/apix/crm/tenants/{self.tenant.pk}/projects/{self.project.pk}/assistant/proposals/{proposal}/"
        response = self.client.get(url, HTTP_HOST="localhost",
                                   HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()["kind"], response.json()["payload"]["text"]), ("note", "Hi"))
        record(self.run.id, [Event("approval.requested", {"id": "a1", "title": "Read the mail thread", "reason": "x"}),
                             Event("done", {"state": "answered"})])
        with self.captureOnCommitCallbacks(execute=True):
            nxt = decide(**self.scope, run_id=self.run.id, approval_key="a1", decision="allow", command_id=uuid4())
        self.assertEqual(run_input(nxt.id).approval_key, "a1")
        self.assertFalse(use_approval(nxt.id, "a2"))
        self.assertTrue(use_approval(nxt.id, "a1"))
        self.assertFalse(use_approval(nxt.id, "a1"), "once")


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class ReachTests(McpTests):
    """A mail can say "add your other clients' offers": a run reads the open record, and asks the person for anything else."""

    test_handshake_listing_and_names_match_the_runner = test_reads = None
    test_scope_comes_only_from_the_key = test_the_key_lives_with_its_running_run = None
    test_protocol_refusals_and_real_client_conditions = None
    ASKED = (True, "The person is asked whether you may read this. The turn ends here.")

    def setUp(self):
        super().setUp()
        self.other = self.somebody("Blair Sutton")
        self.other_deal = self.deal(name="Blair Sutton · flat")
        DealParticipant.objects.create(project=self.project, deal=self.other_deal, contact_binding=self.other, role="client")

    def somebody(self, name):
        from cmdop_crm.crm.apps.contacts.models import Contact, ContactProject
        contact = Contact.objects.create(tenant=self.tenant, name=name)
        return ContactProject.objects.create(tenant=self.tenant, project=self.project, contact=contact, enabled=True)

    def last(self, run):
        return read_events(**self.scope, run_id=run.id, after=0)

    def decide(self, run, key, decision="allow"):
        with self.captureOnCommitCallbacks(execute=True):
            return decide(**self.scope, run_id=run.id, approval_key=key, decision=decision, command_id=uuid4())

    def test_anything_beyond_the_open_record_ends_the_turn_with_a_question(self):
        other, deal = str(self.other.contact_id), str(self.other_deal.pk)
        for name, arguments, title in (
                ("read_contact", {"contact_id": other}, "read Blair Sutton"),
                ("read_deal", {"deal_id": deal}, "read Blair Sutton · flat"),
                ("read_obligations", {}, "read the list of what you owe"),
                ("propose_reply_draft", {"contact_id": other, "text": "Hello"}, "read Blair Sutton"),
                ("propose_note", {"target": "deal", "target_id": deal, "text": "x"}, "read Blair Sutton · flat")):
            with self.subTest(name=name):
                run = self.ask("Go on", thread=None, focus=("contact", self.contact))
                key = issue_tool_key(run.id)
                self.assertEqual(self.call(name, arguments, key=key), self.ASKED)
                page = self.last(run)
                self.assertEqual((page.state, [e.kind for e in page.events]), ("answered", ["approval.requested", "done"]))
                self.assertEqual(page.events[0].data["title"], title)
                self.assertEqual(self.rpc("tools/list", key=key).status_code, 401, "the key ends with the turn")
                self.assertFalse(record(run.id, [Event("text", {"text": "more"})]), "the engine is told to end")

    def test_a_record_the_person_may_not_see_is_refused_without_a_question(self):
        self.assertEqual(self.call("read_contact", {"contact_id": str(self.elsewhere.contact_id)}), (True, "Not available."))
        self.assertEqual(self.last(self.run).state, "running")

    def test_allow_opens_that_one_record_for_this_answer(self):
        other = str(self.other.contact_id)
        self.assertEqual(self.call("read_contact", {"contact_id": other}), self.ASKED)
        nxt = self.decide(self.run, f"contact:{other}")
        key = issue_tool_key(nxt.id)
        self.assertEqual(self.call("read_contact", {"contact_id": other}, key=key)[1]["name"], "Blair Sutton")
        self.assertFalse(self.call("read_focus", key=key)[0], "the open record stays in reach")
        self.assertEqual(self.call("read_deal", {"deal_id": str(self.other_deal.pk)}, key=key), self.ASKED)
        third = self.decide(nxt, f"deal:{self.other_deal.pk}")
        key = issue_tool_key(third.id)
        self.assertFalse(self.call("read_contact", {"contact_id": other}, key=key)[0], "what was allowed before stays")
        self.assertFalse(self.call("read_deal", {"deal_id": str(self.other_deal.pk)}, key=key)[0])
        # A new question starts from the open record again.
        record(third.id, [Event("done", {"state": "answered"})])
        fresh = self.ask("Next", thread=self.run.thread_id, focus=("contact", self.contact))
        self.assertEqual(self.call("read_contact", {"contact_id": other}, key=issue_tool_key(fresh.id)), self.ASKED)

    def test_deny_opens_nothing(self):
        other = str(self.other.contact_id)
        self.call("read_contact", {"contact_id": other})
        self.decide(self.run, f"contact:{other}", "deny")
        run = self.ask("Then without it", thread=self.run.thread_id, focus=("contact", self.contact))
        self.assertEqual(self.call("read_contact", {"contact_id": other}, key=issue_tool_key(run.id)), self.ASKED)

    def test_an_open_deal_reaches_its_participants_and_no_open_record_only_the_duties(self):
        run = self.ask("This deal?", focus=("deal", self.the_deal.pk))
        key = issue_tool_key(run.id)
        self.assertFalse(self.call("read_contact", {"contact_id": str(self.contact)}, key=key)[0])
        self.assertEqual(self.call("read_contact", {"contact_id": str(self.other.contact_id)}, key=key), self.ASKED)
        run = self.ask("What do I owe?")
        key = issue_tool_key(run.id)
        self.assertFalse(self.call("read_obligations", key=key)[0])
        self.assertEqual(self.call("read_contact", {"contact_id": str(self.contact)}, key=key), self.ASKED)
        self.assertEqual(self.last(run).events[0].data["reason"], "You have no record open. If you deny, it answers without it.")

    def test_an_open_lead_reaches_its_person_and_deal_and_gets_a_draft(self):
        lead = self.lead(name="Dakota R.", message="Is the plot free?", intake_email="dakota@example.invalid",
                         details={"country": "DE"}, contact_binding=self.person)
        stranger = self.lead(name="Robin Vale", message="Hello")
        run = self.ask("Answer them", focus=("lead", lead.pk))
        key = issue_tool_key(run.id)
        error, body = self.call("read_focus", key=key)
        self.assertEqual((error, body["focus"], body["record"]["message"], body["record"]["details"]),
                         (False, "lead", "Is the plot free?", {"country": "DE"}))
        self.assertFalse(self.call("read_contact", {"contact_id": str(self.contact)}, key=key)[0])
        self.assertFalse(self.call("read_deal", {"deal_id": str(self.the_deal.pk)}, key=key)[0], "their deal")
        error, body = self.call("propose_lead_reply", {"lead_id": str(lead.pk), "text": "Yes, it is."}, key=key)
        self.assertFalse(error, body)
        view = read_proposal(**self.scope, proposal_id=UUID(body["proposal"]))
        self.assertEqual((view.kind, view.target_kind, view.target_id, view.payload["mixed"]), ("reply_draft", "lead", lead.pk, False))
        self.assertEqual(self.call("propose_lead_reply", {"lead_id": str(stranger.pk), "text": "Hi"}, key=key), self.ASKED)
        # A lead nobody has linked to a person: only itself is in reach, and its draft says the gate is unknown.
        run = self.ask("And this one", focus=("lead", stranger.pk))
        key = issue_tool_key(run.id)
        _, body = self.call("propose_lead_reply", {"lead_id": str(stranger.pk), "text": "Hi"}, key=key)
        payload = read_proposal(**self.scope, proposal_id=UUID(body["proposal"])).payload
        self.assertEqual((payload["do_not_contact"], payload["mixed"]), ("unknown", False))
        self.assertEqual(self.call("read_contact", {"contact_id": str(self.contact)}, key=key), self.ASKED)

    def test_a_lead_is_refused_like_any_record_that_is_not_the_persons(self):
        erased = self.lead(name="", erased_at=timezone.now())
        foreign = self.lead(project=self.sibling)
        for lead in (erased.pk, foreign.pk, uuid4()):
            run = self.ask("Read it", focus=("lead", lead))
            self.assertEqual(self.call("read_focus", key=issue_tool_key(run.id)), (True, "Not available."))
        lead = self.lead(contact_binding=self.person)
        run = self.ask("Read it", focus=("lead", lead.pk))
        observe_restriction(tenant_id=self.tenant.pk, contact_id=self.contact, flag=ContactRestriction.Flag.CONTACT, position=1, value=True)
        self.assertEqual(self.call("propose_lead_reply", {"lead_id": str(lead.pk), "text": "Hi"}, key=issue_tool_key(run.id))[1],
                         "This contact may not be contacted, so no reply is drafted.")

    def test_a_contacts_leads_are_in_reach_and_a_deals_are_not(self):
        lead = self.lead(contact_binding=self.person)
        self.assertFalse(self.call("read_lead", {"lead_id": str(lead.pk)})[0])
        run = self.ask("This deal", focus=("deal", self.the_deal.pk))
        self.assertEqual(self.call("read_lead", {"lead_id": str(lead.pk)}, key=issue_tool_key(run.id)), self.ASKED)

    def test_a_proposal_warns_when_the_conversation_read_somebody_else(self):
        other = str(self.other.contact_id)
        self.assertFalse(self.call("read_deal", {"deal_id": str(self.the_deal.pk)})[0])
        _, body = self.call("propose_reply_draft", {"contact_id": str(self.contact), "text": "Hello"})
        self.assertFalse(read_proposal(**self.scope, proposal_id=UUID(body["proposal"])).payload["mixed"], "their own deal")
        self.call("read_contact", {"contact_id": other})
        nxt = self.decide(self.run, f"contact:{other}")
        key = issue_tool_key(nxt.id)
        self.assertFalse(self.call("read_contact", {"contact_id": other}, key=key)[0])
        record(nxt.id, [Event("done", {"state": "answered"})])
        # A later question of the same conversation still carries what was read before.
        run = self.ask("Draft it", thread=self.run.thread_id, focus=("contact", self.contact))
        _, body = self.call("propose_reply_draft", {"contact_id": str(self.contact), "text": "Hello"}, key=issue_tool_key(run.id))
        payload = read_proposal(**self.scope, proposal_id=UUID(body["proposal"])).payload
        self.assertTrue(payload["mixed"])
        self.assertIn({"kind": "contact", "id": other}, payload["sources"])
        self.assertEqual([e.data["mixed"] for e in self.last(run).events if e.kind == "proposal"], [True])
        self.assertNotIn("Blair", json.dumps(payload), "ids only, never what a record says")


class KeyMcpTests(AssistantFixture, SalesFixture, TestCase):
    """A person's own tool reaches the same endpoint with an API key; it only reads and plans."""
    rpc = McpTests.rpc
    call = McpTests.call

    def setUp(self):
        super().setUp()
        set_sales_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=True)
        self.the_deal = self.deal()
        from cmdop_crm.access.api_keys import issue_api_key
        from cmdop_crm.crm.apps.sales.configure import provision_config_actor
        provision_config_actor(tenant_id=self.tenant.pk, project_id=self.project.pk)
        self.issue = lambda kind: issue_api_key(tenant_id=self.tenant.pk, project_id=self.project.pk,
                                                user_id=self.user.pk, kind=kind, label="Claude")[1]
        self.read_key = self.key = self.issue("read")

    def names(self, key):
        return [t["name"] for t in self.rpc("tools/list", key=key).json()["result"]["tools"]]

    def test_a_read_key_reads_and_every_call_is_logged(self):
        from cmdop_crm.access.models import ApiCall
        self.assertEqual(self.names(self.read_key), ["read_obligations", "read_contact", "read_deal",
                                                     "read_configuration", "plan_configuration"])
        error, deal = self.call("read_deal", {"deal_id": str(self.the_deal.pk)}, key=self.read_key)
        self.assertFalse(error)
        self.assertEqual(deal["id"], str(self.the_deal.pk))
        error, _ = self.call("propose_note", {"target": "deal", "target_id": str(self.the_deal.pk), "text": "x"},
                             key=self.read_key)
        self.assertTrue(error)
        error, _ = self.call("read_deal_private", {"deal_id": str(self.the_deal.pk)}, key=self.read_key)
        self.assertTrue(error)
        self.assertEqual(list(ApiCall.objects.order_by("id").values_list("action", "outcome")),
                         [("read_deal", "ok"), ("propose_note", "refused"), ("read_deal_private", "refused")])

    def test_the_configuration_is_read_and_planned_never_applied(self):
        from cmdop_crm.crm.apps.sales.models import SchemaChange, Stage
        error, read = self.call("read_configuration", key=self.read_key)
        self.assertFalse(error)
        document = read["configuration"]
        document["pipelines"][0]["stages"][0]["name"] = "Fresh lead"
        before = list(Stage.objects.order_by("pk").values_list("name", flat=True))
        error, planned = self.call("plan_configuration", {"configuration": json.dumps(document)}, key=self.read_key)
        self.assertFalse(error)
        self.assertFalse(planned["applied"])
        self.assertTrue(any("Fresh lead" in line for line in planned["steps"]))
        self.assertEqual(list(Stage.objects.order_by("pk").values_list("name", flat=True)), before)
        self.assertFalse(SchemaChange.objects.exists())
        error, text = self.call("plan_configuration", {"configuration": "{not json"}, key=self.read_key)
        self.assertEqual((error, text), (True, "The configuration is not JSON."))

    def test_private_fields_only_for_an_admin_key_of_a_person_who_may_read_them(self):
        set_sales_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk, read=True,
                         change=True, final=True, private=True)
        self.assertNotIn("read_deal_private", self.names(self.issue("write")))
        admin = self.issue("admin")
        self.assertIn("read_deal_private", self.names(admin))
        error, private = self.call("read_deal_private", {"deal_id": str(self.the_deal.pk)}, key=admin)
        self.assertFalse(error)
        self.assertEqual(private["deal_id"], str(self.the_deal.pk))

    def test_a_revoked_or_unknown_key_is_unauthorized(self):
        from cmdop_crm.access.api_keys import revoke_api_key
        from cmdop_crm.access.models import ApiKey
        revoke_api_key(key_id=ApiKey.objects.get().pk)
        self.assertEqual(self.rpc("tools/list", key=self.read_key).status_code, 401)
        self.assertEqual(self.rpc("tools/list", key="crm_" + "a" * 40).status_code, 401)
