"""The event contract and both engine adapters, on synthetic recorded streams. No CLI runs."""
import json
from pathlib import Path

from django.test import SimpleTestCase

from cmdop_crm.crm.apps.assistant.adapters import ClaudeAdapter, CodexAdapter
from cmdop_crm.crm.apps.assistant.events import ERROR_TEXT, Event, schema, validate

FIXTURES = Path(__file__).parent / "fixtures"
SCHEMA = Path(__file__).resolve().parents[1] / "events.schema.json"
TOOLS = {"mcp__crm__read_obligations": "Read What I owe", "mcp__crm__read_thread": "Read the thread"}
LEAKS = ("/srv/example", "toolu_", "item_", "Invalid API key", "synthetic)", "filter", "Example failure", "cat /etc", "Not logged in")


def replay(adapter, name):
    events = []
    for line in (FIXTURES / f"{name}.jsonl").read_text().splitlines():
        events += adapter.feed(line)
        if adapter.failed:
            break
    return events


def answer(events):
    return "".join(e.data["text"] for e in events if e.kind in ("text.delta", "text"))


def kinds(events):
    return [e.kind for e in events]


class TokenLimitTests(SimpleTestCase):
    def feed(self, adapter, **event):
        return adapter.feed(json.dumps({"type": "stream_event", "event": event}))

    def test_an_answer_that_reads_too_much_is_stopped_while_it_runs(self):
        adapter = ClaudeAdapter(TOOLS)
        start = {"usage": {"input_tokens": 1000, "cache_read_input_tokens": 150_000, "cache_creation_input_tokens": 9000, "output_tokens": 1}}
        self.assertEqual(self.feed(adapter, type="message_start", message=start), [])
        for total in (500, 900):  # a running total, not added twice
            self.assertEqual(self.feed(adapter, type="message_delta", usage={"output_tokens": total}), [])
        self.assertEqual(self.feed(adapter, type="message_start", message=start), [])
        events = self.feed(adapter, type="message_start", message=start)
        self.assertEqual(events[0].data, {"input_tokens": 480_000, "output_tokens": 902})
        self.assertEqual([(e.kind, e.data.get("code") or e.data.get("state")) for e in events[1:]], [("error", "limit"), ("done", "failed")])
        self.assertTrue(adapter.failed and adapter.finished)

    def test_a_strange_count_is_not_an_error(self):
        adapter = ClaudeAdapter(TOOLS)
        for event in ({"type": "message_start"}, {"type": "message_start", "message": {"usage": {"input_tokens": "many"}}},
                      {"type": "message_delta", "usage": {"output_tokens": -5}}, {"type": "message_delta", "usage": None}):
            self.assertEqual(self.feed(adapter, **event), [])


class ContractTests(SimpleTestCase):
    def test_published_schema_matches_the_code(self):
        self.assertEqual(json.loads(SCHEMA.read_text()), schema())

    def test_events_are_validated(self):
        Event("text", {"text": "Hello"})
        for kind, data in (("other", {}), ("text", {}), ("text", {"text": 1}), ("text", {"text": "a", "extra": 1}),
                           ("done", {"state": "maybe"}), ("usage", {"input_tokens": -1, "output_tokens": 0}),
                           ("step.finished", {"id": "a", "ok": 1}), ("text", {"text": "x" * 100_001})):
            with self.subTest(kind=kind, data=data), self.assertRaises(ValueError):
                validate(kind, data)


class ClaudeTests(SimpleTestCase):
    def test_an_answer_streams_steps_text_usage_and_done(self):
        adapter = ClaudeAdapter(TOOLS)
        events = replay(adapter, "claude-answer")
        self.assertEqual(kinds(events), ["status", "step.started", "step.finished", "status", "text.delta",
                                         "text.delta", "usage", "done"])
        self.assertEqual(answer(events), "Three people are waiting.")
        self.assertEqual(events[1].data, {"id": "s1", "title": "Read What I owe"})
        self.assertEqual(events[3].data, {"state": "retrying"})
        self.assertEqual(events[-2].data, {"input_tokens": 1200, "output_tokens": 80})
        self.assertEqual(events[-1].data, {"state": "answered"})
        self.assertEqual(adapter.session_id, "5b1c9e2a-7f3d-4c8e-9a61-0d2e4f6a8b10")
        self.assertFalse(adapter.failed)
        self.assertEqual(adapter.feed('{"type":"result","subtype":"success"}'), [])  # nothing after done

    def test_refusals_and_failures_close_the_run_with_a_fixed_message(self):
        for name, code in (("claude-foreign-tool", "refused_tool"), ("claude-unknown-step", "refused_tool"),
                           ("claude-signed-out", "signed_out"), ("claude-api-401", "signed_out"),
                           ("claude-engine-error", "engine")):
            with self.subTest(name=name):
                adapter = ClaudeAdapter(TOOLS)
                events = replay(adapter, name)
                self.assertTrue(adapter.failed)
                self.assertEqual(events[-2].data, {"code": code, "message": ERROR_TEXT[code]})
                self.assertEqual(events[-1].data, {"state": "failed"})

    def test_malformed_output_and_unsafe_session_ids_fail(self):
        for line in ("not json", "[1,2]", json.dumps({"type": "system", "subtype": "init", "session_id": "../x",
                                                       "tools": []})):
            with self.subTest(line=line):
                adapter = ClaudeAdapter(TOOLS)
                events = adapter.feed(line)
                self.assertTrue(adapter.failed)
                self.assertEqual(events[0].data["code"], "output")

    def test_process_end_without_a_result(self):
        for options, state, code in (({"stopped": True}, "stopped", None), ({"timed_out": True}, "failed", "timeout"),
                                     ({}, "failed", "engine")):
            with self.subTest(options=options):
                adapter = ClaudeAdapter(TOOLS)
                adapter.feed(
                    (FIXTURES / "claude-answer.jsonl").read_text().splitlines()[0])
                events = adapter.end(**options)
                self.assertEqual(events[-1].data, {"state": state})
                if code:
                    self.assertEqual(events[0].data["code"], code)
                self.assertEqual(adapter.end(), [])


class CodexTests(SimpleTestCase):
    def test_an_answer_with_a_crm_tool(self):
        adapter = CodexAdapter(TOOLS)
        events = replay(adapter, "codex-answer")
        self.assertEqual(kinds(events), ["status", "step.started", "step.finished", "text", "usage", "done"])
        self.assertEqual(events[1].data, {"id": "s1", "title": "Read the thread"})
        self.assertEqual(events[2].data, {"id": "s1", "ok": True})
        self.assertEqual(answer(events), "Offer Tuesday or Thursday at 10:00.")
        self.assertEqual(adapter.session_id, "0a1b2c3d-4e5f-6789-abcd-ef0123456789")

    def test_a_command_or_a_failed_turn_closes_the_run(self):
        for name, code in (("codex-command", "refused_tool"), ("codex-failed", "engine")):
            with self.subTest(name=name):
                adapter = CodexAdapter(TOOLS)
                events = replay(adapter, name)
                self.assertTrue(adapter.failed)
                self.assertEqual(events[-2].data["code"], code)


class TextOnceTests(SimpleTestCase):
    def test_an_unstreamed_block_is_sent_whole_once(self):
        adapter = ClaudeAdapter(TOOLS)
        lines = (FIXTURES / "claude-answer.jsonl").read_text().splitlines()
        events = []
        for line in lines:
            if '"stream_event"' in line and "text_delta" in line:
                continue  # partial messages off
            events += adapter.feed(line)
        self.assertEqual(answer(events), "Three people are waiting.")
        self.assertIn("text", kinds(events))


class RedactionTests(SimpleTestCase):
    def test_no_input_output_path_or_engine_text_leaves_an_adapter(self):
        for cls, names in ((ClaudeAdapter, ("claude-answer", "claude-signed-out", "claude-api-401", "claude-engine-error",
                                            "claude-unknown-step")),
                           (CodexAdapter, ("codex-answer", "codex-command", "codex-failed"))):
            for name in names:
                with self.subTest(name=name):
                    adapter = cls(TOOLS)
                    events = replay(adapter, name)
                    wire = json.dumps([{"kind": e.kind, "data": e.data} for e in events])
                    for leak in LEAKS:
                        self.assertNotIn(leak, wire)
                    self.assertNotIn(adapter.session_id or "-", wire)
