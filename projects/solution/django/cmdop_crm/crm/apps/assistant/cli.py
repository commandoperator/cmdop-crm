"""The headless CLI runner: one engine process per turn.

`CRM_ASSISTANT_RUNNER = "cmdop_crm.crm.apps.assistant.cli.CliRunner"` with `CRM_ASSISTANT_CLI = {...}`:
- `command`: the executable as an absolute path, plus any fixed leading arguments;
- `home`: the deployment's own HOME, where the service account is signed in (never a person's own);
- `tmp_root`: where each run gets its own empty folder, removed when the run ends;
- `mcp_url`: CRM's MCP endpoint for the agent; without it the agent has no tools;
- optional limits: `timeout`, `idle`, `output_limit`, `line_limit`, `batch`, `heartbeat` (seconds and bytes).

Only Claude Code is admitted. Its flags were read from `claude --help` of Claude Code 2.1.332; they are checked again
against the installed CLI before a real account runs. Codex stays out until its resume and MCP flags are
verified the same way.

The child gets an explicit environment (HOME, TMPDIR, PATH, locale) and inherits nothing, so the app's secrets never
reach it. The prompt goes on stdin. Stderr is discarded: engine text never reaches logs or events. Output is read
without blocking, capped per line and in total, and recorded in batches. Between batches a heartbeat `record(run, [])`
notices Stop, a withdrawn grant and the deadline; the child's process group is then killed and reaped. Every exit
path ends the run.
"""
import json
import os
import selectors
import shutil
import signal
import subprocess
import tempfile
import logging
import threading
import time
from urllib.parse import urlsplit

from django.conf import settings
from django.db import connections

from .adapters import ClaudeAdapter
from .events import Event, error
from .queue import RULES
from .runner import Runner
from .services import forget_session, issue_tool_key, record, run_input
from .tools import TITLES

logger = logging.getLogger(__name__)
DEFAULTS = {"timeout": 600.0, "idle": 120.0, "output_limit": 8_000_000, "line_limit": 4_000_000, "batch": 0.25,
            "heartbeat": 1.0}
PATH = "/usr/local/bin:/usr/bin:/bin"
PROMPT_LIMIT = 24 * 1024


def _directory(value, name):
    if type(value) is not str or not os.path.isabs(value) or not os.path.isdir(value):
        raise ValueError(f"CRM_ASSISTANT_CLI[{name!r}] must be an existing absolute directory.")
    return value


class CliRunner(Runner):
    def __init__(self):
        conf = dict(getattr(settings, "CRM_ASSISTANT_CLI", None) or {})
        self.engine = conf.get("engine", "claude")
        if self.engine != "claude":
            raise ValueError("Only the Claude CLI is admitted until the Codex flags are verified.")
        command = conf.get("command")
        if (not isinstance(command, (list, tuple)) or not command or not all(type(x) is str and x for x in command)
                or not os.path.isabs(command[0])):
            raise ValueError("CRM_ASSISTANT_CLI['command'] must start with an absolute executable path.")
        self.command = list(command)
        self.home = _directory(conf.get("home"), "home")
        self.tmp_root = _directory(conf.get("tmp_root"), "tmp_root")
        self.mcp_url = conf.get("mcp_url")
        if self.mcp_url is not None:
            parts = urlsplit(self.mcp_url) if type(self.mcp_url) is str else None
            loopback = parts is not None and parts.hostname in ("127.0.0.1", "localhost", "::1")
            if parts is None or parts.scheme not in ("http", "https") or (parts.scheme == "http" and not loopback):
                raise ValueError("CRM_ASSISTANT_CLI['mcp_url'] must be https, or http on the loopback host.")
        for key, default in DEFAULTS.items():
            value = conf.get(key, default)
            if type(value) not in (int, float) or value <= 0:
                raise ValueError(f"CRM_ASSISTANT_CLI[{key!r}] must be positive.")
            setattr(self, key, value)
        self._children = {}

    # Runner interface ---------------------------------------------------------------------------------------

    def start(self, run_id):
        threading.Thread(target=self._thread, args=(run_id,), name=f"assistant-{run_id}", daemon=True).start()

    def stop(self, run_id):
        """A hint: the process that holds the child kills it now; any other notices Stop at its next heartbeat."""
        child = self._children.get(run_id)
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)  # the pump sees the end, reaps and records `stopped`
            except (ProcessLookupError, PermissionError):
                pass

    def _thread(self, run_id):
        try:
            self.execute(run_id)
        except Exception:
            logger.exception("Assistant run %s ended with a runner error.", run_id)
        finally:
            connections.close_all()

    # One turn ---------------------------------------------------------------------------------------------------

    def argv(self, spec, mcp_config):
        argv = [*self.command, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--strict-mcp-config", "--mcp-config", mcp_config,
                "--setting-sources", "", "--tools", "", "--permission-mode", "dontAsk",
                "--allowedTools", ",".join(TITLES)]
        if spec.resume_session:
            argv += ["--resume", spec.resume_session]
        return argv

    def prompt(self, spec):
        text = (f"The person allowed once: {spec.approval}. Continue the previous task."
                if spec.approval else spec.question)
        focus = (f"\n\nThe person has a {spec.focus_kind} open; read_focus returns it." if spec.focus_kind else "")
        body = f"{RULES}{focus}\n\n<question>\n{text}\n</question>"
        data = body.encode("utf-8")
        if len(data) > PROMPT_LIMIT:
            raise ValueError("Prompt too long.")
        message = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": body}]}}
        return (json.dumps(message) + "\n").encode("utf-8")

    def execute(self, run_id):
        """Run one turn to its end. Every path records the run's closing events."""
        spec = run_input(run_id)
        if spec is None:
            record(run_id, [])  # a withdrawn grant fails the run here; a finished run is left as it is
            return
        adapter = ClaudeAdapter(TITLES)
        state = {"stopped": False, "timed_out": False, "code": None, "text": False, "error": None}
        workdir = child = None
        try:
            try:
                workdir = tempfile.mkdtemp(prefix="run-", dir=self.tmp_root)
            except OSError:
                state["code"] = "unavailable"
                return
            config = os.path.join(workdir, "mcp.json")
            servers = {}
            if self.mcp_url:
                key = issue_tool_key(run_id)
                if key is None:
                    return  # the run ended meanwhile; nothing to start
                servers = {"crm": {"type": "http", "url": self.mcp_url, "headers": {"Authorization": f"Bearer {key}"}}}
            descriptor = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as handle:
                json.dump({"mcpServers": servers}, handle)
            prompt = self.prompt(spec)
            env = {"HOME": self.home, "TMPDIR": workdir, "PATH": PATH, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
            try:
                child = subprocess.Popen(self.argv(spec, config), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, cwd=workdir, env=env, start_new_session=True)
            except OSError:
                state["code"] = "unavailable"
                return
            self._children[run_id] = child
            try:
                child.stdin.write(prompt)
                child.stdin.close()
            except OSError:
                pass  # the child exited at once; its output (or none) decides
            self._pump(run_id, child, adapter, state)
        except Exception:
            state["code"] = state["code"] or "engine"
            raise
        finally:
            if child is not None:
                _kill(child)
            self._children.pop(run_id, None)
            if not adapter.finished:
                closing = ([error(state["code"]), Event("done", {"state": "failed"})] if state["code"]
                           else adapter.end(stopped=state["stopped"], timed_out=state["timed_out"]))
                state["error"] = next((e.data["code"] for e in closing if e.kind == "error"), state["error"])
                record(run_id, closing, engine_session=adapter.session_id)
            # Only an engine failure before any text suggests a lost session; signed out, timeout or a refused tool
            # say nothing about it.
            if spec.resume_session and not state["text"] and state["error"] == "engine":
                forget_session(run_id)
            if workdir is not None:
                shutil.rmtree(workdir, ignore_errors=True)

    def _pump(self, run_id, child, adapter, state):
        fd = child.stdout.fileno()
        os.set_blocking(fd, False)
        selector = selectors.DefaultSelector()
        selector.register(fd, selectors.EVENT_READ)
        start = time.monotonic()
        last_output = last_beat = start
        buffer, total, batch, batch_start = b"", 0, [], None

        def flush():
            nonlocal batch, batch_start, last_beat
            keep = record(run_id, batch, engine_session=adapter.session_id)
            batch, batch_start, last_beat = [], None, time.monotonic()
            return keep

        try:
            while True:
                now = time.monotonic()
                if now - start >= self.timeout or now - last_output >= self.idle:
                    state["timed_out"] = True
                    break
                eof = False
                if selector.select(timeout=min(self.heartbeat, self.batch)):
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        eof = True
                    else:
                        last_output = time.monotonic()
                        total += len(chunk)
                        if total > self.output_limit:
                            state["code"] = "output"
                            break
                        lines = (buffer + chunk).split(b"\n")
                        buffer = lines.pop()
                        if len(buffer) > self.line_limit:
                            state["code"] = "output"
                            break
                        for raw in lines:
                            self._feed(adapter, raw, batch, state)
                            if adapter.finished:
                                break
                if eof and buffer.strip() and not adapter.finished:
                    self._feed(adapter, buffer, batch, state)
                if batch and batch_start is None:
                    batch_start = time.monotonic()
                if adapter.finished or eof or (batch and time.monotonic() - batch_start >= self.batch):
                    keep = flush()
                    if adapter.finished:
                        return
                    if not keep:
                        state["stopped"] = True
                        return
                    if eof:
                        return
                elif time.monotonic() - last_beat >= self.heartbeat:
                    if not flush():
                        state["stopped"] = True
                        return
            if batch and state["code"] is None:
                flush()
        finally:
            selector.close()

    @staticmethod
    def _feed(adapter, raw, batch, state):
        if not raw.strip():
            return
        events = adapter.feed(raw.decode("utf-8", "replace"))
        for event in events:
            if event.kind in ("text", "text.delta"):
                state["text"] = True
            elif event.kind == "error":
                state["error"] = event.data["code"]
        batch.extend(events)


def _kill(child):
    """Kill the child's whole process group and reap it."""
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    if child.stdout is not None:
        child.stdout.close()
