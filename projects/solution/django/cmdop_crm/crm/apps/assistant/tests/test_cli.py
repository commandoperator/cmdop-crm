"""The CLI runner against a stub binary that replays recorded streams. No real CLI and no model."""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest import SkipTest
from unittest.mock import patch
from uuid import uuid4

from django.apps import apps
from django.test import TestCase, override_settings

if not apps.is_installed("cmdop_crm.crm.apps.assistant"):
    raise SkipTest("The assistant requires its registered PostgreSQL profile.")

from cmdop_crm.crm.apps.assistant import cli
from cmdop_crm.crm.apps.assistant import runner as runners
from cmdop_crm.crm.apps.assistant.cli import CliRunner
from cmdop_crm.crm.apps.assistant.models import Run, Thread
from cmdop_crm.crm.apps.assistant.services import assistant_access, read_events, stop
from cmdop_crm.crm.apps.assistant.tools import TITLES

from .test_runs import SCRIPTED, AssistantFixture, ScriptedRunner, answer

STUB = str(Path(__file__).with_name("stub_cli.py"))
SENTINEL = "CRM_ASSISTANT_TEST_SECRET"


@override_settings(CRM_ASSISTANT_RUNNER=SCRIPTED)
class CliRunnerTests(AssistantFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp(prefix="crm-cli-home-")
        self.tmp_root = tempfile.mkdtemp(prefix="crm-cli-runs-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(shutil.rmtree, self.tmp_root, True)
        os.environ[SENTINEL] = "must-not-reach-the-child"
        self.addCleanup(os.environ.pop, SENTINEL, None)

    def cli(self, mode, **limits):
        conf = {"command": [sys.executable, STUB, mode], "home": self.home, "tmp_root": self.tmp_root,
                "idle": 5, "timeout": 20, "batch": 0.05, "heartbeat": 0.1, **limits}
        with override_settings(CRM_ASSISTANT_CLI=conf):
            return CliRunner()

    def turn(self, mode, question="What do I owe today?", thread=None, **limits):
        run = self.ask(question, thread=thread)
        self.cli(mode, **limits).execute(run.id)
        return run, read_events(**self.scope, run_id=run.id, after=0)

    def seen(self):
        return json.loads(Path(self.home, "last.json").read_text())

    def child_is_up(self):
        try:
            return bool(self.seen())
        except (FileNotFoundError, json.JSONDecodeError):
            return False

    def assert_clean(self):
        self.assertEqual(os.listdir(self.tmp_root), [], "the run's folder is removed")
        pid = self.seen()["pid"]
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_an_answer_with_exact_flags_a_bare_environment_and_the_prompt_on_stdin(self):
        run, page = self.turn("claude-answer")
        self.assertEqual(page.state, "answered")
        self.assertTrue(answer(page.events))
        seen = self.seen()
        args = seen["args"]
        self.assertEqual(args[:6], ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"])
        for flag, value in (("--mcp-config", None), ("--setting-sources", ""), ("--tools", ""),
                            ("--permission-mode", "dontAsk")):
            self.assertIn(flag, args)
            if value is not None:
                self.assertEqual(args[args.index(flag) + 1], value)
        self.assertIn("--strict-mcp-config", args)
        self.assertIn("--include-partial-messages", args)
        self.assertEqual(set(args[args.index("--allowedTools") + 1].split(",")), set(TITLES))
        self.assertNotIn("--resume", args)
        self.assertNotIn("What do I owe", " ".join(args), "the question never goes in argv")
        self.assertEqual(set(seen["env"]) - {"PWD", "SHLVL", "_", "LC_CTYPE"}, {"HOME", "TMPDIR", "PATH", "LANG", "LC_ALL"})
        self.assertNotIn(SENTINEL, seen["env"])
        self.assertEqual(seen["env"]["HOME"], self.home)
        self.assertEqual(seen["cwd"], seen["env"]["TMPDIR"])
        self.assertEqual(seen["workdir_files"], ["mcp.json"])
        message = json.loads(seen["stdin"])
        self.assertIn("What do I owe today?", message["message"]["content"][0]["text"])
        self.assert_clean()
        session = Thread.objects.get(pk=run.thread_id).engine_session
        self.assertTrue(session)
        self.turn("claude-answer", "And tomorrow?", thread=run.thread_id)
        args = self.seen()["args"]
        self.assertEqual(args[args.index("--resume") + 1], session)

    def test_the_mcp_config_carries_only_crm_with_the_runs_own_key(self):
        run, page = self.turn("claude-answer", mcp_url="http://127.0.0.1:8000/apix/crm/assistant/mcp/")
        seen = self.seen()
        self.assertEqual(seen["mcp_mode"], "0o600")
        servers = seen["mcp"]["mcpServers"]
        self.assertEqual(list(servers), ["crm"])
        self.assertEqual(servers["crm"]["url"], "http://127.0.0.1:8000/apix/crm/assistant/mcp/")
        key = servers["crm"]["headers"]["Authorization"].removeprefix("Bearer ")
        self.assertGreaterEqual(len(key), 40)
        self.assertNotIn(key, " ".join(seen["args"]))
        self.assertEqual(Run.objects.get(pk=run.id).tool_key_digest, "", "the key ends with the run")
        with override_settings(CRM_ASSISTANT_CLI={"command": [sys.executable], "home": self.home,
                                                  "tmp_root": self.tmp_root, "mcp_url": "http://crm.example/mcp"}):
            with self.assertRaises(ValueError):
                CliRunner()

    def test_a_foreign_tool_ends_the_run(self):
        run, page = self.turn("claude-foreign-tool")
        self.assertEqual(page.state, "failed")
        self.assertIn("refused_tool", [e.data.get("code") for e in page.events])
        self.assert_clean()

    def test_silence_times_out_and_the_child_is_reaped(self):
        run, page = self.turn("hang", idle=0.4)
        self.assertEqual((page.state, page.events[-2].data["code"]), ("failed", "timeout"))
        self.assert_clean()

    def test_endless_output_is_cut(self):
        run, page = self.turn("flood", output_limit=200_000)
        self.assertEqual((page.state, page.events[-2].data["code"]), ("failed", "output"))
        self.assert_clean()

    def test_exit_without_output_and_a_missing_binary_end_the_run(self):
        run, page = self.turn("silent-exit")
        self.assertEqual((page.state, page.events[-2].data["code"]), ("failed", "engine"))
        missing = self.ask("Anyone there?")
        with override_settings(CRM_ASSISTANT_CLI={"command": ["/nonexistent/claude"], "home": self.home,
                                                  "tmp_root": self.tmp_root}):
            CliRunner().execute(missing.id)
        page = read_events(**self.scope, run_id=missing.id, after=0)
        self.assertEqual((page.state, page.events[-2].data["code"]), ("failed", "unavailable"))
        self.assertEqual(os.listdir(self.tmp_root), [])

    def test_stop_is_noticed_at_the_heartbeat(self):
        run = self.ask()
        stop(**self.scope, run_id=run.id, command_id=uuid4())
        record = cli.record

        def once_the_child_is_up(*args, **kwargs):  # a busy machine needs longer than a heartbeat to start it
            deadline = time.monotonic() + 15
            while not self.child_is_up() and time.monotonic() < deadline:
                time.sleep(0.02)
            return record(*args, **kwargs)

        with patch.object(cli, "record", once_the_child_is_up):
            self.cli("hang", idle=30, timeout=40).execute(run.id)
        page = read_events(**self.scope, run_id=run.id, after=0)
        self.assertEqual((page.state, page.events[-1].data), ("stopped", {"state": "stopped"}))
        self.assert_clean()

    def test_a_stop_that_kills_the_child_ends_as_stopped_and_keeps_the_session(self):
        first, _ = self.turn("claude-answer")
        session = Thread.objects.get(pk=first.thread_id).engine_session
        run = self.ask("Again?", thread=first.thread_id)
        stop(**self.scope, run_id=run.id, command_id=uuid4())
        self.cli("silent-exit").execute(run.id)
        page = read_events(**self.scope, run_id=run.id, after=0)
        self.assertEqual((page.state, page.events[-1].data), ("stopped", {"state": "stopped"}))
        self.assertEqual(Thread.objects.get(pk=first.thread_id).engine_session, session)

    def test_a_signed_out_engine_keeps_the_session(self):
        first, _ = self.turn("claude-answer")
        session = Thread.objects.get(pk=first.thread_id).engine_session
        _, page = self.turn("claude-signed-out", "Again?", thread=first.thread_id)
        self.assertEqual(page.state, "failed")
        self.assertEqual(Thread.objects.get(pk=first.thread_id).engine_session, session)

    def test_a_withdrawn_grant_fails_the_run_without_starting_the_engine(self):
        run = self.ask()
        self.allow(self.project, use=False)
        self.cli("claude-answer").execute(run.id)
        self.assertEqual(Run.objects.get(pk=run.id).state, "failed")
        self.assertFalse(Path(self.home, "last.json").exists())

    def test_a_resumed_turn_that_fails_before_any_text_forgets_the_session(self):
        first, _ = self.turn("claude-answer")
        self.assertTrue(Thread.objects.get(pk=first.thread_id).engine_session)
        _, page = self.turn("claude-engine-error", "Again?", thread=first.thread_id)
        self.assertEqual(page.state, "failed")
        self.assertTrue(Thread.objects.get(pk=first.thread_id).engine_session, "it wrote text, so the session lives")
        _, page = self.turn("silent-exit", "Once more?", thread=first.thread_id)
        self.assertEqual(page.state, "failed")
        self.assertEqual(Thread.objects.get(pk=first.thread_id).engine_session, "")
        self.turn("claude-answer", "Fresh start?", thread=first.thread_id)
        self.assertNotIn("--resume", self.seen()["args"])

    def test_bad_settings_make_the_assistant_unavailable(self):
        for conf in ({}, {"command": ["claude"], "home": self.home, "tmp_root": self.tmp_root},
                     {"command": [sys.executable], "home": "relative", "tmp_root": self.tmp_root},
                     {"engine": "codex", "command": [sys.executable], "home": self.home, "tmp_root": self.tmp_root}):
            with self.subTest(conf=sorted(conf)), override_settings(
                    CRM_ASSISTANT_RUNNER="cmdop_crm.crm.apps.assistant.cli.CliRunner", CRM_ASSISTANT_CLI=conf):
                runners._load.cache_clear()
                with self.assertLogs("cmdop_crm.crm.apps.assistant.runner", "ERROR"):
                    self.assertEqual(assistant_access(**self.scope).runner, "unavailable")
        runners._load.cache_clear()
        self.assertEqual(ScriptedRunner.stopped, [])
