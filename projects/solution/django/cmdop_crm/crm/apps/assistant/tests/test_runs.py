"""Threads, runs and the event log, with a scripted runner. No CLI runs."""
import json
from datetime import timedelta
from unittest import SkipTest
from uuid import uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

if not apps.is_installed("cmdop_crm.crm.apps.assistant"):
    raise SkipTest("The assistant requires its registered PostgreSQL profile.")

from cmdop_crm.access.directory import set_directory_access
from cmdop_crm.access.models import Membership, ProjectAccess
from cmdop_crm.access.services import AccessUnavailable
from cmdop_crm.crm.apps.assistant import runner as runners
from cmdop_crm.crm.apps.assistant.adapters import ClaudeAdapter
from cmdop_crm.crm.apps.assistant.events import Event
from cmdop_crm.crm.apps.assistant.models import Run, Thread
from cmdop_crm.crm.apps.assistant.services import (
    Busy, NotPending, RunnerUnavailable, ask, assistant_access, decide, list_threads, read_events, read_thread,
    record, run_input, stop,
)
from cmdop_crm.crm.apps.contacts.services import CommandConflict
from cmdop_crm.crm.apps.contacts.tests.test_directory import DirectoryFixture

from .test_adapters import FIXTURES, TOOLS

SCRIPTED = "cmdop_crm.crm.apps.assistant.tests.test_runs.ScriptedRunner"


class BrokenRunner(runners.Runner):
    def start(self, run_id):
        raise RuntimeError("cannot start")

    def stop(self, run_id):
        pass


class ScriptedRunner(runners.Runner):
    """Records what it was asked to do. The test plays the engine's part through `record`."""
    started, stopped = [], []

    def start(self, run_id):
        self.started.append(run_id)

    def stop(self, run_id):
        self.stopped.append(run_id)


def play(run_id, fixture):
    """Feed a recorded Claude stream through the adapter into the log, as the runner does."""
    adapter = ClaudeAdapter(TOOLS)
    for line in (FIXTURES / f"{fixture}.jsonl").read_text().splitlines():
        events = adapter.feed(line)
        if events and not record(run_id, events, engine_session=adapter.session_id):
            return
    record(run_id, adapter.end())


def answer(events):
    return "".join(e.data["text"] for e in events if e.kind in ("text.delta", "text"))


class AssistantFixture(DirectoryFixture):
    def setUp(self):
        super().setUp()
        runners._load.cache_clear()
        ScriptedRunner.started.clear()
        ScriptedRunner.stopped.clear()
        self.allow(self.project)

    def allow(self, project, use=True, user=None):
        return set_directory_access(tenant_id=project.tenant_id, project_id=project.pk,
                                    user_id=(user or self.user).pk, read=True, create=False, assistant_use=use)

    def ask(self, question="What do I owe today?", thread=None, key=None, **scope_changes):
        with self.captureOnCommitCallbacks(execute=True):
            return ask(**(self.scope | scope_changes), thread_id=thread, question=question, command_id=key or uuid4())

    def events(self, run, after=0, **scope_changes):
        return read_events(**(self.scope | scope_changes), run_id=run.id, after=after)


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class RunTests(AssistantFixture, TestCase):
    def test_ask_starts_one_run_and_the_log_reads_once_in_order(self):
        run = self.ask()
        self.assertEqual((run.state, run.last_seq, run.question), ("running", 0, "What do I owe today?"))
        self.assertEqual(ScriptedRunner.started, [run.id])
        self.assertEqual(run_input(run.id).question, "What do I owe today?")
        self.assertIsNone(run_input(run.id).resume_session)
        record(run.id, [Event("status", {"state": "running"}), Event("text.delta", {"text": "You owe "})])
        first = self.events(run)
        self.assertEqual([e.seq for e in first.events], [1, 2])
        play_rest = [Event("text.delta", {"text": "two "}), Event("text.delta", {"text": "replies."}),
                     Event("done", {"state": "answered"})]
        self.assertFalse(record(run.id, play_rest))
        rest = self.events(run, after=first.last_seq)
        self.assertEqual([e.seq for e in rest.events], [3, 4])
        self.assertEqual(rest.events[0].data, {"text": "two replies."}, "deltas that arrive together are one event")
        self.assertEqual((rest.state, rest.last_seq), ("answered", 4))
        self.assertEqual(answer(first.events + rest.events), "You owe two replies.")
        self.assertEqual(self.events(run, after=4).events, ())
        self.assertFalse(record(run.id, [Event("text", {"text": "late"})]), "a finished run takes no more events")

    def test_recorded_stream_through_the_adapter_and_the_session_is_kept_but_never_shown(self):
        run = self.ask()
        play(run.id, "claude-answer")
        page = self.events(run)
        self.assertEqual(page.state, "answered")
        self.assertTrue(answer(page.events))
        self.assertEqual(page.events[-1].data, {"state": "answered"})
        self.assertEqual([e.seq for e in page.events], list(range(1, page.last_seq + 1)))
        session = Thread.objects.get(pk=run.thread_id).engine_session
        self.assertTrue(session)
        self.assertNotIn(session, json.dumps([e.data for e in page.events]))
        follow = self.ask("And tomorrow?", thread=run.thread_id)
        self.assertEqual(run_input(follow.id).resume_session, session)

    def test_one_run_per_thread_and_a_new_thread_is_separate(self):
        run = self.ask()
        with self.assertRaises(Busy):
            self.ask("Again?", thread=run.thread_id)
        other = self.ask("Another thread")
        self.assertNotEqual(other.thread_id, run.thread_id)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Run.objects.create(thread_id=run.thread_id, tenant=self.tenant, project=self.project, owner=self.user,
                               question="x", deadline=timezone.now())

    def test_stop_asks_the_runner_and_the_runner_closes_the_run(self):
        run = self.ask()
        with self.captureOnCommitCallbacks(execute=True):
            stopped = stop(**self.scope, run_id=run.id, command_id=uuid4())
        self.assertEqual((stopped.state, ScriptedRunner.stopped), ("running", [run.id]))
        self.assertFalse(record(run.id, [Event("text.delta", {"text": "partial"})]), "the runner must end now")
        adapter = ClaudeAdapter(TOOLS)
        record(run.id, adapter.end(stopped=True))
        page = self.events(run)
        self.assertEqual(page.state, "stopped")
        self.assertEqual(page.events[-1].data, {"state": "stopped"})
        again = stop(**self.scope, run_id=run.id, command_id=uuid4())
        self.assertEqual(again.state, "stopped")

    def test_a_late_run_fails_as_timeout_on_read(self):
        run = self.ask()
        Run.objects.filter(pk=run.id).update(deadline=timezone.now() - timedelta(minutes=5))
        with self.captureOnCommitCallbacks(execute=True):
            page = self.events(run)
        self.assertEqual(page.state, "failed")
        self.assertEqual([e.kind for e in page.events], ["error", "done"])
        self.assertEqual(page.events[0].data["code"], "timeout")
        self.assertEqual(ScriptedRunner.stopped, [run.id])

    def test_a_late_run_does_not_keep_the_thread_busy(self):
        run = self.ask()
        Run.objects.filter(pk=run.id).update(deadline=timezone.now() - timedelta(minutes=5))
        self.assertEqual([t.active for t in list_threads(**self.scope)], [False])
        follow = self.ask("Still there?", thread=run.thread_id)
        self.assertEqual((Run.objects.get(pk=run.id).state, follow.state), ("failed", "running"))

    def test_a_run_must_match_its_threads_tenant_project_and_owner(self):
        run = self.ask()
        Run.objects.filter(pk=run.id).update(state="answered", finished_at=timezone.now())
        stranger = get_user_model().objects.create_user(email="other@example.invalid", password=None)
        for wrong in (dict(project=self.sibling), dict(owner=stranger),
                      dict(tenant=self.foreign_tenant, project=self.foreign_project)):
            fields = dict(tenant=self.tenant, project=self.project, owner=self.user) | wrong
            with self.subTest(wrong=sorted(wrong)), transaction.atomic(), self.assertRaises(IntegrityError):
                Run.objects.create(thread_id=run.thread_id, question="x", deadline=timezone.now(), **fields)

    def test_command_receipts(self):
        key = uuid4()
        run = self.ask(key=key)
        self.assertEqual(self.ask(key=key).id, run.id)
        self.assertEqual(len(ScriptedRunner.started), 1)
        with self.assertRaises(CommandConflict):
            self.ask("Something else", key=key)
        with self.assertRaises(CommandConflict):
            stop(**self.scope, run_id=run.id, command_id=key)

    def test_question_limits(self):
        for bad in ("", "   ", None, "é" * (8 * 1024 + 1)):
            with self.subTest(bad=bad if bad is None else len(bad)), self.assertRaises(ValueError):
                self.ask(bad)
        self.assertEqual(self.ask("  trimmed  ").question, "trimmed")
        long = self.ask("word " * 40)
        self.assertLessEqual(len(Thread.objects.get(pk=long.thread_id).title), 80)

    def test_runner_writes_only_valid_events_and_safe_session_ids(self):
        run = self.ask()
        with self.assertRaises(TypeError):
            record(run.id, [{"kind": "text", "data": {"text": "raw"}}])
        with self.assertRaises(ValueError):
            record(run.id, [], engine_session="../../etc/passwd")
        self.assertEqual(self.events(run).last_seq, 0)


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class ApprovalTests(AssistantFixture, TestCase):
    def ask_for_approval(self):
        run = self.ask("Draft and send the reply")
        self.assertFalse(record(run.id, [
            Event("approval.requested", {"id": "a1", "title": "Read the mail thread", "reason": "To draft a reply"}),
            Event("done", {"state": "answered"})]))
        return run

    def test_allow_once_starts_the_next_run_with_the_grant(self):
        run = self.ask_for_approval()
        thread = read_thread(**self.scope, thread_id=run.thread_id)
        self.assertEqual([(a.key, a.decision) for a in thread.runs[0].approvals], [("a1", None)])
        key = uuid4()
        with self.captureOnCommitCallbacks(execute=True):
            nxt = decide(**self.scope, run_id=run.id, approval_key="a1", decision="allow", command_id=key)
        self.assertEqual((nxt.thread_id, nxt.state, nxt.question), (run.thread_id, "running", ""))
        self.assertEqual(ScriptedRunner.started, [run.id, nxt.id])
        self.assertEqual(run_input(nxt.id).approval, "Read the mail thread")
        self.assertEqual(decide(**self.scope, run_id=run.id, approval_key="a1", decision="allow", command_id=key).id,
                         nxt.id)
        with self.assertRaises(NotPending):
            decide(**self.scope, run_id=run.id, approval_key="a1", decision="deny", command_id=uuid4())

    def test_deny_starts_nothing_and_only_the_latest_turn_can_be_decided(self):
        run = self.ask_for_approval()
        denied = decide(**self.scope, run_id=run.id, approval_key="a1", decision="deny", command_id=uuid4())
        self.assertEqual((denied.id, len(ScriptedRunner.started)), (run.id, 1))
        older = self.ask_for_approval()
        later = self.ask("Next question", thread=None)
        self.assertNotEqual(later.thread_id, older.thread_id)
        follow = self.ask("Next in the same thread", thread=older.thread_id)
        record(follow.id, [Event("done", {"state": "answered"})])
        with self.assertRaises(NotPending):
            decide(**self.scope, run_id=older.id, approval_key="a1", decision="allow", command_id=uuid4())
        with self.assertRaises(AccessUnavailable):
            decide(**self.scope, run_id=older.id, approval_key="nope", decision="allow", command_id=uuid4())
        with self.assertRaises(ValueError):
            decide(**self.scope, run_id=older.id, approval_key="a1", decision="always", command_id=uuid4())


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class IsolationTests(AssistantFixture, TestCase):
    def test_threads_are_one_persons_in_one_project(self):
        run = self.ask()
        colleague = get_user_model().objects.create_user(email="colleague@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=colleague, enabled=True)
        self.allow(self.project, user=colleague)
        theirs = dict(self.scope, actor_id=colleague.pk)
        self.assertEqual(list_threads(**theirs), ())
        for read in (lambda s: read_events(**s, run_id=run.id, after=0),
                     lambda s: read_thread(**s, thread_id=run.thread_id)):
            with self.subTest(read=read), self.assertRaises(AccessUnavailable):
                read(theirs)
        with self.assertRaises(AccessUnavailable):
            stop(**theirs, run_id=run.id, command_id=uuid4())
        with self.assertRaises(AccessUnavailable):
            ask(**theirs, thread_id=run.thread_id, question="Mine now?", command_id=uuid4())
        self.allow(self.sibling)
        sibling = dict(self.scope, project_id=self.sibling.pk)
        self.assertEqual(list_threads(**sibling), ())
        with self.assertRaises(AccessUnavailable):
            read_events(**sibling, run_id=run.id, after=0)
        foreign = dict(self.scope, tenant_id=self.foreign_tenant.pk, project_id=self.foreign_project.pk)
        with self.assertRaises(AccessUnavailable):
            list_threads(**foreign)
        self.assertEqual([t.id for t in list_threads(**self.scope)], [run.thread_id])

    def test_grant_requires_read_and_withdrawing_read_withdraws_it(self):
        access = ProjectAccess.objects.get(project=self.project, membership__user=self.user)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            ProjectAccess.objects.filter(pk=access.pk).update(directory_read=False)
        with self.assertRaises(ValueError):
            set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                                 read=False, create=False, assistant_use=True)
        self.grant(self.project, read=True, create=True)
        self.assertFalse(assistant_access(**self.scope).use)
        with self.assertRaises(AccessUnavailable):
            self.ask()

    def test_a_grant_withdrawn_mid_run_ends_the_run_and_its_reads(self):
        run = self.ask()
        self.assertTrue(record(run.id, [Event("text.delta", {"text": "Working"})]))
        self.allow(self.project, use=False)
        self.assertIsNone(run_input(run.id))
        self.assertFalse(record(run.id, [Event("text.delta", {"text": " on it"})]))
        self.assertEqual(Run.objects.get(pk=run.id).state, "failed")
        with self.assertRaises(AccessUnavailable):
            self.events(run)
        self.allow(self.project)
        page = self.events(run)
        self.assertEqual([e.kind for e in page.events], ["text.delta", "error", "done"])
        self.assertEqual(page.events[1].data["code"], "unavailable")
        self.assertNotIn("on it", answer(page.events))


class RunnerAvailabilityTests(DirectoryFixture, TestCase):
    @override_settings(CRM_ASSISTANT_RUNNER="cmdop_crm.crm.apps.assistant.tests.test_runs.BrokenRunner")
    def test_a_runner_that_cannot_start_fails_the_run_and_frees_the_thread(self):
        with self.captureOnCommitCallbacks(execute=True):
            run = ask(**self.scope, thread_id=None, question="Hello?", command_id=uuid4())
        page = read_events(**self.scope, run_id=run.id, after=0)
        self.assertEqual((page.state, [e.kind for e in page.events]), ("failed", ["error", "done"]))
        self.assertEqual(page.events[0].data["code"], "unavailable")
        with self.captureOnCommitCallbacks(execute=True):
            again = ask(**self.scope, thread_id=run.thread_id, question="Again?", command_id=uuid4())
        self.assertNotEqual(again.id, run.id)

    def setUp(self):
        super().setUp()
        runners._load.cache_clear()
        set_directory_access(tenant_id=self.tenant.pk, project_id=self.project.pk, user_id=self.user.pk,
                             read=True, create=False, assistant_use=True)

    @override_settings(CRM_ASSISTANT_RUNNER=None)
    def test_no_runner_is_an_explicit_capability_and_ask_is_refused(self):
        self.assertEqual(assistant_access(**self.scope), type(assistant_access(**self.scope))(
            use=True, runner="unavailable", engine=None))
        with self.assertRaises(RunnerUnavailable):
            ask(**self.scope, thread_id=None, question="Hello?", command_id=uuid4())
        self.assertFalse(Thread.objects.exists())


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class AssistantHttpTests(AssistantFixture, TestCase):
    def url(self, tail="", project=None):
        return f"/apix/crm/tenants/{self.tenant.pk}/projects/{(project or self.project).pk}/assistant/{tail}"

    def call(self, method, url, body=None, user=None, token=True):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(user or self.user)}"} if token else {}
        if body is None:
            return getattr(self.client, method)(url, HTTP_HOST="localhost", **headers)
        with self.captureOnCommitCallbacks(execute=True):
            return getattr(self.client, method)(url, data=json.dumps(body), content_type="application/json",
                                                HTTP_HOST="localhost", **headers)

    def test_ask_poll_stop_and_thread(self):
        access = self.call("get", self.url("access/"))
        self.assertEqual(access.status_code, 200, access.content)
        self.assertEqual(access.json(), {"use": True, "runner": "ready", "engine": "claude"})
        self.assertEqual(set(access["Cache-Control"].split(", ")), {"private", "no-store"})
        asked = self.call("post", self.url("threads/"), {"commandId": str(uuid4()), "question": "What do I owe?"})
        self.assertEqual(asked.status_code, 200, asked.content)
        run = asked.json()
        self.assertEqual((run["state"], run["lastSeq"], run["events"]), ("running", 0, []))
        record(ScriptedRunner.started[0], [Event("text.delta", {"text": "Two replies."})])
        page = self.call("get", self.url(f"runs/{run['id']}/events/?after=0"))
        self.assertEqual(page.status_code, 200, page.content)
        self.assertEqual(page.json()["events"], [{"seq": 1, "kind": "text.delta", "data": {"text": "Two replies."}}])
        self.assertEqual(self.call("get", self.url(f"runs/{run['id']}/events/?after=1")).json()["events"], [])
        busy = self.call("post", self.url("threads/"), {"commandId": str(uuid4()), "threadId": run["threadId"],
                                                       "question": "Again"})
        self.assertEqual(busy.status_code, 409)
        stopped = self.call("post", self.url(f"runs/{run['id']}/stop/"), {"commandId": str(uuid4())})
        self.assertEqual(stopped.status_code, 200, stopped.content)
        threads = self.call("get", self.url("threads/")).json()["threads"]
        self.assertEqual([(t["id"], t["title"], t["active"]) for t in threads],
                         [(run["threadId"], "What do I owe?", True)])
        thread = self.call("get", self.url(f"threads/{run['threadId']}/")).json()
        self.assertEqual([r["id"] for r in thread["runs"]], [run["id"]])
        self.assertNotIn("engine_session", json.dumps(thread))
        self.assertNotIn("engineSession", json.dumps(thread))

    def test_refusals(self):
        body = {"commandId": str(uuid4()), "question": "Hello?"}
        self.assertEqual(self.call("post", self.url("threads/"), body | {"extra": 1}).status_code, 400)
        self.assertEqual(self.call("post", self.url("threads/"), body | {"question": ""}).status_code, 400)
        self.assertEqual(self.call("get", self.url("threads/"), token=False).status_code, 401)
        self.assertEqual(self.call("get", self.url("threads/?x=1")).status_code, 400)
        refused = self.call("get", self.url("threads/", project=self.sibling))
        self.assertEqual((refused.status_code, refused.json()), (403, {"detail": "Assistant unavailable."}))
        self.assertEqual(self.call("get", self.url(f"threads/{uuid4()}/")).status_code, 403)
        run = self.call("post", self.url("threads/"), body).json()
        for after in ("-1", "01", "x", "²"):
            with self.subTest(after=after):
                self.assertEqual(self.call("get", self.url(f"runs/{run['id']}/events/?after={after}")).status_code,
                                 400)
        decided = self.call("post", self.url(f"runs/{run['id']}/decide/"),
                            {"commandId": str(uuid4()), "approval": "a1", "decision": "allow"})
        self.assertEqual(decided.status_code, 403)
        self.assertEqual(self.call("get", self.url(f"runs/{run['id']}/stop/")).status_code, 405)
        stranger = get_user_model().objects.create_user(email="stranger@example.invalid", password=None)
        Membership.objects.create(tenant=self.tenant, user=stranger, enabled=True)
        self.assertEqual(self.call("get", self.url("threads/"), user=stranger).status_code, 403)
        self.assertEqual(self.call("get", self.url(f"runs/{run['id']}/events/"), user=stranger).status_code, 403)
