"""The worker and the gate against stand-ins for the CRM, the engine and the provider. Loopback only, no key and no model."""
import copy
import json
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "solution/django/cmdop_crm/crm/apps/assistant"
stage = tempfile.TemporaryDirectory()
package = Path(stage.name) / "engine"
package.mkdir()
(package / "__init__.py").write_text("")
for name in ("adapters.py", "events.py", "tools.py"):  # as the Dockerfile copies them
    shutil.copy(ENGINE / name, package / name)
sys.path[:0] = [stage.name, str(HERE)]
import gate  # noqa: E402
import request_rules  # noqa: E402
import worker  # noqa: E402

WORKER_KEY, RUN_KEY, PROVIDER_KEY = "w" * 43, "r" * 43, "provider-key-of-the-business"
RUN = "00000000-0000-4000-8000-0000000000aa"


def server(case, handler):
    found = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=found.serve_forever, daemon=True).start()
    case.addCleanup(found.server_close)
    case.addCleanup(found.shutdown)
    return found.server_port


class AssistantTests(unittest.TestCase):
    def setUp(self):
        case = self
        self.reports, self.requests, self.provider, self.lose, self.stop_after = {}, [], [], 0, None

        class Crm(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.requests.append((self.path, dict(self.headers)))
                wanted = RUN_KEY if self.path.endswith("/mcp/") else WORKER_KEY
                status, answer = 200, {}
                if self.headers["Authorization"] != f"Bearer {wanted}":
                    status = 401
                elif self.path.endswith("/events/"):
                    case.reports.setdefault(body["number"], body["events"])
                    case.model = body.get("model", case.model)
                    if case.lose:
                        case.lose -= 1
                        return self.connection.close()
                    answer = {"go_on": case.stop_after is None or body["number"] < case.stop_after}
                elif self.path.endswith("/mcp/"):
                    answer = {"record": "Dakota"}
                elif self.path.endswith("/next/"):
                    answer = getattr(case, "next_run", {"run": None})
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_):
                pass

        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                case.provider.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                case.bodies.append(body)
                if case.moved:
                    self.send_response(307)
                    self.send_header("Location", "http://127.0.0.1:1/")
                    return self.end_headers()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(case.answer)

            def log_message(self, *_):
                pass

        self.model = None
        self.moved, self.bodies, self.answer, self.budget = False, [], b"ok", request_rules.Budget()
        self.budget.open(RUN_KEY, 60)
        crm, provider = server(self, Crm), server(self, Provider)
        handler = type("Gate", (gate.Gate,), {"crm": ("127.0.0.1", crm), "crm_host": "crm-django", "key": PROVIDER_KEY, "models": frozenset({"claude-sonnet-5-6"}), "budget": self.budget,
                                              "connect_api": staticmethod(lambda: HTTPConnection("127.0.0.1", provider, timeout=5)),
                                              "log_request": lambda *_: None})
        self.gate = f"http://127.0.0.1:{server(self, handler)}"
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = root.name

    def turn(self, question, seconds=20, key=WORKER_KEY):
        run = {"id": RUN, "prompt": question, "rules": "Rules", "key": RUN_KEY, "tools": ["mcp__crm__read_focus"], "seconds": seconds}
        worker.Turn(worker.Crm(self.gate, key), run, [sys.executable, str(HERE / "stub_engine.py")], self.gate, self.root).execute()
        self.assertEqual(list(Path(self.root).iterdir()), [], "nothing of a run stays on the disk")
        return [e for number in sorted(self.reports) for e in self.reports[number]]

    def text(self, events):
        return "".join(e["data"]["text"] for e in events if e["kind"] == "text")

    def test_a_question_is_answered_with_the_tool_and_the_businesss_key(self):
        events = self.turn("Who waits?")
        self.assertEqual([e["kind"] for e in events], ["status", "step.started", "step.finished", "text", "usage", "done"])
        self.assertEqual(self.text(events), 'tool 200 {"record": "Dakota"} model 200 ok')
        self.assertEqual(self.model, "claude-sonnet-5-6")
        (path, headers), = self.provider
        self.assertEqual((path, headers["x-api-key"]), ("/v1/messages", PROVIDER_KEY))
        self.assertNotIn("authorization", headers)
        self.assertEqual({h["Host"] for _, h in self.requests}, {"crm-django"})

    def test_the_engine_sees_no_secret_and_reaches_nothing_else(self):
        found = json.loads(self.text(self.turn("PROBE")))
        self.assertEqual([e for e in found["env"] if e != "__CF_USER_TEXT_ENCODING"],
                         ["ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_DISABLE_ADVISOR_TOOL", "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS",
                          "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "CLAUDE_CODE_MAX_OUTPUT_TOKENS",
                          "DISABLE_AUTOUPDATER",
                          "HOME", "LANG", "LC_ALL", "MCP_CONNECTION_NONBLOCKING", "PATH", "TMPDIR"])
        self.assertEqual((found["files"], found["home"], found["mode"]), (["home", "mcp.json"], [], "0o600"))
        self.assertEqual((found["admin"], found["queue"], found["other"]), (404, 401, 404))
        self.assertEqual((found["stranger"], self.provider), (401, []), "a stranger's key opens nothing")

    def test_bad_ends_are_reported(self):
        for question, seconds, code in (("CRASH", 20, "engine"), ("HANG", 1, "timeout"), ("FOREIGN", 20, "refused_tool")):
            with self.subTest(question):
                self.reports.clear()
                events = self.turn(question, seconds)
                self.assertEqual([(e["kind"], e["data"].get("code") or e["data"].get("state")) for e in events[-2:]],
                                 [("error", code), ("done", "failed")])

    def test_stop_ends_the_engine_within_two_seconds(self):
        self.stop_after = 2
        start = time.monotonic()
        events = self.turn("HANG")
        self.assertLess(time.monotonic() - start, 4)
        self.assertEqual(events[-1], {"kind": "done", "data": {"state": "stopped"}})

    def test_a_lost_answer_repeats_the_same_report(self):
        self.lose = 2
        events = self.turn("Who waits?")
        self.assertEqual([e["kind"] for e in events], ["status", "step.started", "step.finished", "text", "usage", "done"])
        self.assertGreater(sum(p.endswith("/events/") for p, _ in self.requests), len(self.reports))

    def test_a_wrong_worker_key_ends_quietly(self):
        self.assertEqual(self.turn("Who waits?", key="x" * 43), [])

    def test_the_gate_knows_only_its_addresses(self):
        for path in ("/", "/internal/assistant/", "/internal/assistant/next", "/internal/web-health/", "/internal/assistant/next/../../admin/",
                     f"/internal/assistant/runs/{RUN}/events/?x=1", "/internal/assistant/runs/1/events/", "/provider/v1/files", "/provider/v1/messages?x=1",
                     "/provider/v1/messages/../files", "http://example.net/provider/v1/messages", "//example.net/"):
            self.assertIsNone(gate.target(path), path)
        self.assertEqual(gate.target("/provider/v1/messages?beta=true"), ("api", "/v1/messages?beta=true"))
        connection = HTTPConnection(*self.gate[7:].split(":"), timeout=5)
        for method in ("GET", "PUT", "DELETE", "CONNECT"):
            connection.request(method, "/internal/assistant/next/")
            answer = connection.getresponse()
            answer.read()
            self.assertEqual(answer.status, 501)
            connection.close()
        self.assertEqual((self.requests, self.provider), ([], []))

    def send(self, body, key=RUN_KEY, path="/provider/v1/messages", **headers):
        connection = HTTPConnection(*self.gate[7:].split(":"), timeout=5)
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        connection.request("POST", path, raw, {"x-api-key": key, "Content-Type": "application/json", **headers})
        answer = connection.getresponse()
        answer.read()
        connection.close()
        return answer.status

    def normal(self):
        source = (HERE / "stub_engine.py").read_text()
        return copy.deepcopy(eval(source.split("NORMAL = ")[1].split("\n\n\n")[0], {}))

    def test_an_ordinary_request_passes_unchanged(self):
        raw = json.dumps(self.normal(), indent=1).encode()
        self.assertEqual(self.send(raw, **{"anthropic-beta": "mcp-client-2025-11-20,files-api-2025-04-14", "anthropic-workspace-id": "other"}), 200)
        self.assertEqual(self.bodies, [raw])
        self.assertFalse({"anthropic-beta", "anthropic-workspace-id"} & set(self.provider[0][1]))

    def test_a_request_that_could_carry_text_out_is_refused(self):
        url = {"type": "url", "url": "https://example.net/?q=secret"}
        block = lambda b: lambda n: n["messages"][0].update(content=[b])  # noqa: E731
        result = lambda b: lambda n: n["messages"][2]["content"][0].update(content=[b])  # noqa: E731
        tool = lambda t: lambda n: n["tools"].append(t)  # noqa: E731
        put = lambda **k: lambda n: n.update(k)  # noqa: E731
        bad = {
            "connected server": put(mcp_servers=[url]), "container": put(container="c1"), "unknown field": put(surprise=1), "thread": put(thread={"id": "t"}),
            "speed": put(speed="fast"), "web fetch": tool({"type": "web_fetch_20250910", "name": "web_fetch"}), "web search": tool({"type": "web_search_20250305", "name": "web_search"}),
            "code": tool({"type": "code_execution_20250825", "name": "code_execution"}), "foreign tool": tool({"name": "Bash", "input_schema": {}}),
            "server tool under our name": tool({"type": "web_fetch_20250910", "name": "mcp__crm__read_focus"}), "toolset": tool({"type": "mcp_toolset", "mcp_server_name": "x"}),
            "picture": block({"type": "image", "source": url}), "document": block({"type": "document", "source": url}), "file": block({"type": "container_upload", "file_id": "f"}),
            "picture in a result": result({"type": "image", "source": url}), "document in a result": result({"type": "document", "source": url}),
            "source on a text": block({"type": "text", "text": "x", "source": url}), "foreign call": block({"type": "tool_use", "id": "1", "name": "Bash", "input": {}}),
            "server call": block({"type": "server_tool_use", "id": "1", "name": "web_fetch", "input": url}), "picture in the rules": put(system=[{"type": "image", "source": url}]),
            "a person in the metadata": put(metadata={"user_id": '{"device_id":"avery@example.net"}'}), "an account in the metadata": put(metadata={"user_id": '{"account_uuid":"7"}'}),
            "words in the metadata": put(metadata={"user_id": "x"}), "more metadata": put(metadata={"user_id": "{}", "mail": "x"}), "new metadata": put(metadata={"user_id": '{"email":"x"}'}),
            "other model": put(model="claude-other"), "no model": lambda n: n.pop("model"), "too long": put(max_tokens=16_001), "no length": lambda n: n.pop("max_tokens"),
            "true as length": put(max_tokens=True), "system role": lambda n: n["messages"][0].update(role="system"), "words for messages": put(messages="x"), "no block type": block({}),
        }
        for label, change in bad.items():
            with self.subTest(label):
                body = self.normal()
                change(body)
                self.assertEqual(self.send(body), 400)
        for raw in (b"", b"[]", b"null", b"{", b'{"model":"claude-sonnet-5-6","model":"x"}', json.dumps(self.normal()).encode("utf-16"), b"[" * 100_000):
            self.assertEqual(self.send(raw), 400)
        self.assertEqual(self.send(self.normal() | {"mcp_servers": []}, path="/provider/v1/messages/count_tokens"), 400)
        self.assertEqual(self.provider, [])

    def test_a_run_has_its_tokens_and_no_more(self):
        self.budget.tokens = 20_000
        self.answer = (b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":9,"cache_read_input_tokens":7000,"output_tokens":1}}}\n\n'
                       b'data: {"type":"message_delta","usage":{"output_tokens":491}}\n\n')
        self.assertEqual([self.send(self.normal()) for _ in range(3)], [200, 200, 403])
        self.assertEqual(self.budget.runs[self.budget._mark(RUN_KEY)][0], 15_000)
        self.budget.open("second" * 8, 60)
        self.answer = json.dumps({"usage": {"input_tokens": 100, "output_tokens": 5}}).encode()
        self.assertEqual(self.send(self.normal(), key="second" * 8), 200)
        self.assertEqual(self.budget.runs[self.budget._mark("second" * 8)][0], 105)
        self.budget.open("third" * 9, 60)
        self.answer = b"no count"
        self.assertEqual([self.send(self.normal(), key="third" * 9) for _ in range(3)], [200, 200, 403], "an answer without a count costs its reserve")

    def test_the_gate_learns_a_run_only_from_the_crm(self):
        self.budget.runs.clear()
        self.assertEqual(self.send(self.normal()), 401)
        self.next_run = {"run": {"id": RUN, "key": RUN_KEY, "seconds": 60}}
        self.assertEqual(self.send({}, path="/internal/assistant/next/", Authorization="Bearer wrong"), 401)
        self.assertEqual(self.send(self.normal()), 401)
        self.assertEqual(worker.Crm(self.gate, WORKER_KEY).next()["id"], RUN)
        self.assertEqual(self.send(self.normal()), 200)
        self.budget.open(RUN_KEY, -1)
        self.assertEqual(self.send(self.normal()), 401, "a run that is over")

    def test_the_gate_follows_no_redirect(self):
        self.moved = True
        self.assertIn("model 502", self.text(self.turn("Who waits?")))


if __name__ == "__main__":
    unittest.main()
