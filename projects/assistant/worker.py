"""The assistant's worker: takes one question from the CRM, runs one engine process for it, sends its events back.

It holds one key of the CRM and nothing else: no database, no person's session, no provider key. It reaches one address, the gate
(gate.py), which passes three paths of the CRM and the engine maker's API. Standard library only; `engine/` is Core's own adapter,
copied from cmdop_crm/crm/apps/assistant when the image is built.

Environment: ASSISTANT_GATE (http://assistant-gate:8080), ASSISTANT_COMMAND (JSON list, the engine's program), ASSISTANT_THREADS,
ASSISTANT_MODELS (the first one answers).
"""
import http.client
import json
import logging
import os
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from engine.adapters import ClaudeAdapter
from engine.events import Event, error
from engine.tools import TITLES

log = logging.getLogger("assistant.worker")
IDLE, OUTPUT, LINE, BATCH, BEAT = 120.0, 8_000_000, 4_000_000, 0.25, 1.0
PATIENCE = 45.0  # seconds without the CRM before a run is given up; the CRM gives it up after 60
REPORT_EVENTS = 100


class Refused(Exception):
    """The CRM answered no: a wrong key, an unknown run or a report it does not accept."""


class Crm:
    def __init__(self, gate, key):
        parts = urlsplit(gate)
        if parts.scheme != "http" or not parts.hostname or parts.path not in ("", "/"):
            raise ValueError("ASSISTANT_GATE is http://name:port")
        self.host, self.port, self.key = parts.hostname, parts.port or 80, key

    def post(self, path, body):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=15)
        try:
            connection.request("POST", path, json.dumps(body), {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            response = connection.getresponse()
            data = response.read(2_000_000)
        finally:
            connection.close()
        if response.status == 204:
            return None
        if 400 <= response.status < 500:
            raise Refused(response.status)
        if response.status != 200:
            raise OSError(f"CRM answered {response.status}")
        return json.loads(data)

    def next(self):
        found = self.post("/internal/assistant/next/", {})
        return found and found["run"]

    def report(self, run_id, number, events, model=None):
        """True to go on. Repeats after a lost answer: the CRM stores one number once."""
        body = {"number": number, "events": [{"kind": e.kind, "data": e.data} for e in events]}
        if model:
            body["model"] = model
        end = time.monotonic() + PATIENCE
        while True:
            try:
                return self.post(f"/internal/assistant/runs/{run_id}/events/", body)["go_on"] is True
            except (OSError, http.client.HTTPException, ValueError):
                if time.monotonic() > end:
                    raise
                time.sleep(1)


class Turn:
    """One run from its prompt to its last event."""

    def __init__(self, crm, run, command, gate, root, model=None):
        self.crm, self.run, self.command, self.gate, self.root, self.model = crm, run, command, gate, root, model
        self.adapter = ClaudeAdapter({name: TITLES[name] for name in run["tools"]})
        self.number, self.go_on = 0, True

    def send(self, events):
        for start in range(0, max(1, len(events)), REPORT_EVENTS):
            self.number += 1
            self.go_on = self.crm.report(self.run["id"], self.number, events[start:start + REPORT_EVENTS], self.adapter.model) and self.go_on
        return self.go_on

    def argv(self, config):
        return [*self.command, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--strict-mcp-config", "--mcp-config", config, "--setting-sources", "", "--tools", "",
                "--permission-mode", "dontAsk", "--allowedTools", ",".join(self.run["tools"]), "--no-session-persistence",
                "--system-prompt", self.run["rules"],  # in place of the engine's own, which is written for work on code
                *(["--model", self.model] if self.model else [])]

    def execute(self):
        folder, child, closing = None, None, None
        try:
            folder = tempfile.mkdtemp(prefix="run-", dir=self.root)
            home = os.path.join(folder, "home")
            os.mkdir(home, 0o700)
            config = os.path.join(folder, "mcp.json")
            with os.fdopen(os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
                json.dump({"mcpServers": {"crm": {"type": "http", "url": self.gate + "/internal/assistant/mcp/",
                                                  "headers": {"Authorization": f"Bearer {self.run['key']}"}}}}, file)
            # The gate knows this run by its key, and puts the business's own key in its place.
            env = {"HOME": home, "TMPDIR": folder, "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                   "ANTHROPIC_BASE_URL": self.gate + "/provider", "ANTHROPIC_API_KEY": self.run["key"], "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "16000", "DISABLE_AUTOUPDATER": "1",
                   "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                   # Without the first the engine starts before our tools are connected; the others keep its requests on the gate's list.
                   "MCP_CONNECTION_NONBLOCKING": "false", "CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS": "1", "CLAUDE_CODE_DISABLE_ADVISOR_TOOL": "1"}
            child = subprocess.Popen(self.argv(config), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     cwd=folder, env=env, start_new_session=True)
            message = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": self.run["prompt"]}]}}
            try:
                child.stdin.write((json.dumps(message) + "\n").encode())
                child.stdin.close()
            except OSError:
                pass  # it ended at once; its output, or none, decides
            closing = self.pump(child)
        except Refused as no:
            log.warning("run %s: the CRM refused a report (%s)", self.run["id"], no)
            self.go_on = False
            return
        except (OSError, http.client.HTTPException, ValueError) as failure:
            log.warning("run %s: %s", self.run["id"], type(failure).__name__)
            closing = [error("unavailable"), Event("done", {"state": "failed"})]
        finally:
            if child is not None:
                kill(child)
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
        if closing:
            try:
                self.send(closing)
            except (Refused, OSError, http.client.HTTPException, ValueError):
                log.warning("run %s: its end was not stored; the CRM ends it by itself", self.run["id"])

    def pump(self, child):
        """Read the engine to its end. Returns the closing events the engine did not send itself."""
        fd, start = child.stdout.fileno(), time.monotonic()
        os.set_blocking(fd, False)
        buffer, total, batch, spoke, sent = b"", 0, [], start, start
        with selectors.DefaultSelector() as selector:
            selector.register(fd, selectors.EVENT_READ)
            while True:
                now = time.monotonic()
                if now - start >= self.run["seconds"] or now - spoke >= IDLE:
                    return batch + self.adapter.end(timed_out=True)
                ended = False
                if selector.select(timeout=BATCH):
                    chunk = os.read(fd, 65536)
                    ended, spoke, total = not chunk, time.monotonic(), total + len(chunk)
                    *lines, buffer = (buffer + chunk).split(b"\n")
                    if total > OUTPUT or len(buffer) > LINE:
                        return [*batch, error("output"), Event("done", {"state": "failed"})]
                    for raw in lines + ([buffer] if ended else []):
                        if raw.strip() and not self.adapter.finished:
                            batch += self.adapter.feed(raw.decode("utf-8", "replace"))
                if self.adapter.finished:
                    return batch
                if ended:
                    return batch + self.adapter.end()
                if (batch and time.monotonic() - sent >= BATCH) or time.monotonic() - sent >= BEAT:
                    go_on, batch, sent = self.send(batch), [], time.monotonic()
                    if not go_on:
                        return self.adapter.end(stopped=True)


def kill(child):
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    child.stdout.close()


def serve(crm, command, gate, root, stopping, model=None):
    while not stopping.is_set():
        try:
            run = crm.next()
        except Refused as no:
            log.error("the CRM refused the worker's key (%s)", no)
            stopping.wait(30)
            continue
        except (OSError, http.client.HTTPException, ValueError):
            stopping.wait(2)
            continue
        if run is None:
            stopping.wait(1)
            continue
        log.info("run %s taken", run["id"])
        Turn(crm, run, command, gate, root, model).execute()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    key = Path("/run/secrets/assistant_worker_key").read_text().strip()
    if len(key) < 32:
        raise SystemExit("assistant_worker_key is too short")
    gate, command = os.environ["ASSISTANT_GATE"].rstrip("/"), json.loads(os.environ["ASSISTANT_COMMAND"])
    if not isinstance(command, list) or not command or not all(type(x) is str for x in command) or not os.path.isabs(command[0]):
        raise SystemExit("ASSISTANT_COMMAND is a JSON list that starts with an absolute path")
    if not os.access(command[0], os.X_OK):
        raise SystemExit("the engine is not installed in this image")  # so the CRM shows the assistant as unavailable
    model = os.environ.get("ASSISTANT_MODELS", "").split(",")[0]
    if not model:
        raise SystemExit("ASSISTANT_MODELS names the model that answers")
    stopping, crm = threading.Event(), Crm(gate, key)
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    threads = [threading.Thread(target=serve, args=(crm, command, gate, "/tmp", stopping, model), daemon=True)
               for _ in range(min(4, int(os.environ.get("ASSISTANT_THREADS", "1"))))]
    for thread in threads:
        thread.start()
    while not stopping.wait(1) and all(t.is_alive() for t in threads):
        pass
    if not stopping.is_set():
        raise SystemExit("a worker thread died")


if __name__ == "__main__":
    main()
