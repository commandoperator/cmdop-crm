"""Runs the real engine through the real worker and gate against a stand-in CRM and a stand-in provider: no key, no account, no internet.

    python3 -B try_engine.py /absolute/path/to/claude

For a new engine version, before it goes into the image. It shows what the engine asks the provider for and whether the gate's list lets it
pass, which tools it offers, and that an answer, a call of our tool, a call of a foreign tool and Stop end as they should. The words of the
"model" are written here, so it says nothing about how well the assistant answers. On a Mac the engine runs in a sandbox that reaches
loopback and sees neither the signed-in person's Claude files nor the keychain. On Linux run it in the assistant's image with
`--network none --read-only --tmpfs /tmp:noexec`, this tree mounted read-only. The report holds field names, never a whole request.
"""
import json
import os
import re
import sys
import tempfile
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_assistant  # noqa: E402, F401  (puts the engine package on the path as the image does)
import gate  # noqa: E402
import request_rules  # noqa: E402
import worker  # noqa: E402

RUN, KEY, WORKER_KEY = "00000000-0000-4000-8000-0000000000aa", "r" * 43, "w" * 43
TOOLS = ["mcp__crm__read_focus", "mcp__crm__propose_note"]
SCHEMA = {"type": "object", "properties": {}, "additionalProperties": False}


def profile(root):
    home = os.path.expanduser("~")
    hidden = " ".join(f'(subpath "{home}/{p}")' for p in (".claude", "Library/Keychains", ".ssh", ".aws", ".config", "Library/Application Support/Claude"))
    return f"""(version 1)(allow default)
(deny network*)(allow network* (local ip "localhost:*") (remote ip "localhost:*"))
(deny file-read* {hidden} (literal "{home}/.claude.json"))
(deny file-write*)(allow file-write* (subpath "{root}") (literal "/dev/null") (literal "/dev/tty") (literal "/dev/dtracehelper"))
(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd.xpc"))"""


class Quiet(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def answer(self, status, data=None, kind="application/json"):
        raw = b"" if data is None else data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def stream(model, block, stop):
    """One answer of the provider, as it streams it."""
    start = {**block, **({"input": {}} if block["type"] == "tool_use" else {"text": ""})}
    delta = {"type": "input_json_delta", "partial_json": "{}"} if block["type"] == "tool_use" else {"type": "text_delta", "text": block["text"]}
    events = [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": model, "content": [], "stop_reason": None,
                                                    "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1}}},
              {"type": "content_block_start", "index": 0, "content_block": start}, {"type": "content_block_delta", "index": 0, "delta": delta},
              {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20}},
              {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def start(handler):
    found = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=found.serve_forever, daemon=True).start()
    return found.server_port


def attempt(engine, root, scene, models, stop_after=None):
    seen = {"requests": [], "refused": [], "events": [], "calls": [], "raw": []}

    class Crm(Quiet):
        def do_POST(self):
            message = json.loads(self.body() or b"{}")
            if self.path.endswith("/events/"):
                seen["events"] += message["events"]
                return self.answer(200, {"go_on": stop_after is None or message["number"] < stop_after})
            method, reply = message.get("method"), None
            if "id" not in message:
                return self.answer(202)
            if method == "initialize":
                reply = {"protocolVersion": message["params"].get("protocolVersion"), "capabilities": {"tools": {}}, "serverInfo": {"name": "crm", "version": "1"}}
            elif method == "tools/list":
                reply = {"tools": [{"name": t.rpartition("__")[2], "description": "A tool of the CRM", "inputSchema": SCHEMA} for t in TOOLS]}
            elif method == "tools/call":
                seen["calls"].append(message["params"]["name"])
                reply = {"content": [{"type": "text", "text": "{\"record\": \"Dakota\"}"}], "isError": False}
            self.answer(200, {"jsonrpc": "2.0", "id": message["id"], "result": reply if reply is not None else {}})

    class Provider(Quiet):
        def do_POST(self):
            body = json.loads(self.body())
            seen["raw"].append(body)
            if self.path.partition("?")[0].endswith("count_tokens"):
                return self.answer(200, {"input_tokens": 1000})
            if scene == "stop":
                time.sleep(20)
            last = json.dumps(body["messages"][-1])
            name = {"tool": TOOLS[0], "foreign": "Bash"}.get(scene)
            if name and "tool_result" not in last:
                block, end = {"type": "tool_use", "id": "toolu_1", "name": name, "input": {}}, "tool_use"
            else:
                block, end = {"type": "text", "text": "Dakota waits."}, "end_turn"
            self.answer(200, stream(body["model"], block, end), "text/event-stream")

    crm, provider, budget = start(Crm), start(Provider), request_rules.Budget()
    budget.open(KEY, 120)

    class Watched(gate.Gate):
        connect_api = staticmethod(lambda: HTTPConnection("127.0.0.1", provider, timeout=30))

        def do_POST(self):
            seen["requests"].append((self.path if self.path.startswith("/provider") else "crm", self.headers.get("anthropic-beta", "")))
            super().do_POST()

        def do_other(self):
            seen["requests"].append((f"{self.command} {self.path}", ""))
            self.refuse(501)

        do_GET = do_HEAD = do_DELETE = do_other

        def refuse(self, status, reason=None):
            seen["refused"].append((status, str(reason or "")))
            super().refuse(status, None)

        def log_request(self, *_):
            pass

    Watched.crm, Watched.crm_host, Watched.key = ("127.0.0.1", crm), "crm-django", "provider-key-of-the-business"
    Watched.models, Watched.budget = frozenset(models), budget
    address = f"http://127.0.0.1:{start(Watched)}"
    sandbox = Path(root) / "engine.sb"
    sandbox.write_text(profile(root))
    run = {"id": RUN, "prompt": "Who waits for me?", "rules": "You are the CRM assistant.", "key": KEY, "tools": TOOLS, "seconds": 60}
    began = time.monotonic()
    worker.Turn(worker.Crm(address, WORKER_KEY), run, ([*(["/usr/bin/sandbox-exec", "-f", str(sandbox)] if sys.platform == "darwin" else []), engine]), address, root, models[0]).execute()
    seen["seconds"] = round(time.monotonic() - began, 1)
    return seen


def shape(value, depth=0):
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in sorted(value.items())} if depth < 2 else sorted(value)
    if isinstance(value, list):
        return [shape(value[0], depth)] if value else []
    return value if isinstance(value, (bool, int)) else type(value).__name__


def main():
    engine, models = os.path.realpath(sys.argv[1]), sys.argv[2].split(",") if len(sys.argv) > 2 else ["claude-sonnet-5-6"]
    with tempfile.TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else "/tmp") as root:
        for scene in ("answer", "tool", "foreign", "stop"):
            seen = attempt(engine, root, scene, models, stop_after=2 if scene == "stop" else None)
            print(f"== {scene}: {seen['seconds']} s; events", [(e["kind"], *[v for v in e["data"].values() if v != ""][:1]) for e in seen["events"]])
            print("   sent:", sorted({(p, b) for p, b in seen["requests"] if p != "crm"}), "refused:", sorted(set(seen["refused"])), "CRM tools called:", seen["calls"])
            for body in seen["raw"][:1]:
                print("   request:", json.dumps(shape({k: v for k, v in body.items() if k not in ("messages", "tools", "system")})))
                print("   tools:", [(t["name"], sorted(t)) for t in body.get("tools", [])], "system bytes:", len(json.dumps(body.get("system", ""))))
                print("   messages:", [(m["role"], [b["type"] for b in m["content"]] if isinstance(m["content"], list) else "text") for m in body["messages"]])
                text = json.dumps(body)
                print("   names of this Mac in the request:", sorted(set(re.findall(re.escape(os.path.expanduser("~")) + r"|darwin|Darwin [\d.]+|Linux [\w.-]+", text))))


if __name__ == "__main__":
    main()
