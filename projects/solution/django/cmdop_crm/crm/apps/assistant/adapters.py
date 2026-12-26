"""Engine adapters: one line of a CLI's JSON-lines output in, neutral events out.

Claude Code runs as `claude -p --input-format stream-json --output-format stream-json --verbose
--include-partial-messages` with only CRM's MCP server. Codex runs as `codex exec --json`. An adapter is fed lines in
order; `failed` tells the runner to kill the process. The adapter keeps the engine's session id for `--resume` and
never puts it, a path, a tool input or output, or engine error text into an event.
"""
import json
import re

from .events import Event, error

SESSION = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MODEL = re.compile(r"[a-z0-9][a-z0-9.-]{2,63}")
LINE_LIMIT = 4_000_000
# Tokens of one answer, in and out, over all its requests. Every tool call sends the whole conversation again.
TOKEN_LIMIT = 400_000


class Adapter:
    def __init__(self, tools):
        """`tools` maps each allowed engine tool name to the step title the panel shows."""
        self.tools = dict(tools)
        self.session_id = None
        self.model = None  # as the provider names it in its answer
        self.failed = False
        self.finished = False
        self._ids = {}
        self._open = set()
        self._streamed = False
        self._in = self._out = self._message_out = 0

    def feed(self, line):
        if self.finished:
            return []
        if len(line) > LINE_LIMIT:
            return self._fail("output")
        try:
            message = json.loads(line)
        except ValueError:
            return self._fail("output")
        if not isinstance(message, dict):
            return self._fail("output")
        return self.translate(message)

    def end(self, *, stopped=False, timed_out=False):
        """The process ended. Returns the closing events if the stream did not close the run itself."""
        if self.finished:
            return []
        if stopped:
            return self._close("stopped")
        return self._fail("timeout" if timed_out else "engine")

    def _session(self, value):
        if isinstance(value, str) and SESSION.match(value) and self.session_id in (None, value):
            self.session_id = value
            return True
        return False

    def _start_step(self, step_id, name):
        if name not in self.tools:
            return self._fail("refused_tool")
        if not isinstance(step_id, str) or not step_id or step_id in self._ids:
            return []
        # Run-local ids: the engine's own ids never leave the adapter.
        local = self._ids[step_id] = f"s{len(self._ids) + 1}"
        self._open.add(local)
        return [Event("step.started", {"id": local, "title": self.tools[name]})]

    def _finish_step(self, step_id, ok):
        local = self._ids.get(step_id)
        if local not in self._open:
            return []
        self._open.discard(local)
        return [Event("step.finished", {"id": local, "ok": bool(ok)})]

    def _spend(self, event):
        """Count what the provider reports while the answer is written. Returns the closing events once it is too much."""
        number = lambda usage, name: usage[name] if type(usage.get(name)) is int and usage[name] > 0 else 0  # noqa: E731
        if event.get("type") == "message_start":
            named = (event.get("message") or {}).get("model")
            if isinstance(named, str) and MODEL.fullmatch(named):
                self.model = named
            usage = (event.get("message") or {}).get("usage") or {}
            self._in += sum(number(usage, n) for n in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            self._message_out = number(usage, "output_tokens")
            self._out += self._message_out
        elif event.get("type") == "message_delta":
            now = max(self._message_out, number(event.get("usage") or {}, "output_tokens"))  # a running total of this message
            self._out, self._message_out = self._out + now - self._message_out, now
        if self._in + self._out <= TOKEN_LIMIT:
            return []
        return [Event("usage", {"input_tokens": self._in, "output_tokens": self._out}), *self._fail("limit")]

    def _fail(self, code):
        self.failed = True
        return [error(code), *self._close("failed")]

    def _close(self, state):
        self.finished = True
        return [Event("done", {"state": state})]


class ClaudeAdapter(Adapter):
    def translate(self, m):
        kind = m.get("type")
        if kind == "system":
            if m.get("subtype") == "init":
                if not self._session(m.get("session_id")):
                    return self._fail("output")
                offered = m.get("tools")
                if not isinstance(offered, list) or any(t not in self.tools for t in offered):
                    return self._fail("refused_tool")
                return [Event("status", {"state": "running"})]
            if m.get("subtype") == "api_retry":
                return [Event("status", {"state": "retrying"})]
            return []
        if kind == "stream_event":
            event = m.get("event") or {}
            if event.get("type") in ("message_start", "message_delta"):
                return self._spend(event)
            if event.get("type") == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str) and delta["text"]:
                    self._streamed = True
                    return [Event("text.delta", {"text": delta["text"]})]
            if event.get("type") == "content_block_start":
                block = event.get("content_block") or {}
                if block.get("type") == "tool_use":
                    return self._start_step(block.get("id"), block.get("name"))
            return []
        if kind == "assistant":
            message = m.get("message") or {}
            if m.get("error") == "authentication_failed":
                return self._fail("signed_out")
            out = []
            for block in message.get("content") or []:
                if block.get("type") == "text" and isinstance(block.get("text"), str) and block["text"]:
                    # The full block repeats what was already streamed as deltas; send it only when it was not.
                    if not self._streamed:
                        out.append(Event("text", {"text": block["text"]}))
                    self._streamed = False
                elif block.get("type") == "tool_use":
                    out += self._start_step(block.get("id"), block.get("name"))
                    if self.failed:
                        return out
            return out
        if kind == "user":
            out = []
            for block in (m.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    out += self._finish_step(block.get("tool_use_id"), not block.get("is_error"))
            return out
        if kind == "result":
            if m.get("api_error_status") == 401 or m.get("error") == "authentication_failed":
                return self._fail("signed_out")
            if m.get("is_error") or m.get("subtype") != "success":
                return self._fail("engine")
            usage = m.get("usage") or {}
            tokens = [usage.get("input_tokens", 0), usage.get("output_tokens", 0)]
            out = []
            if all(type(t) is int and t >= 0 for t in tokens):
                out.append(Event("usage", {"input_tokens": tokens[0], "output_tokens": tokens[1]}))
            return out + self._close("answered")
        return []


class CodexAdapter(Adapter):
    def _tool(self, item):
        return f"mcp__{item.get('server')}__{item.get('tool')}"

    def translate(self, m):
        kind = m.get("type")
        if kind == "thread.started":
            return [] if self._session(m.get("thread_id")) else self._fail("output")
        if kind == "turn.started":
            return [Event("status", {"state": "running"})]
        if kind in ("item.started", "item.completed"):
            item = m.get("item") or {}
            itype = item.get("type")
            if itype in ("command_execution", "file_change", "web_search"):
                return self._fail("refused_tool")
            if itype == "mcp_tool_call":
                if kind == "item.started":
                    return self._start_step(item.get("id"), self._tool(item))
                if self._tool(item) not in self.tools:
                    return self._fail("refused_tool")
                return self._finish_step(item.get("id"), item.get("status") == "completed" and not item.get("error"))
            if itype == "agent_message" and kind == "item.completed":
                text = item.get("text")
                return [Event("text", {"text": text})] if isinstance(text, str) and text else []
            return []
        if kind == "turn.completed":
            usage = m.get("usage") or {}
            tokens = [usage.get("input_tokens", 0), usage.get("output_tokens", 0)]
            out = []
            if all(type(t) is int and t >= 0 for t in tokens):
                out.append(Event("usage", {"input_tokens": tokens[0], "output_tokens": tokens[1]}))
            return out + self._close("answered")
        if kind in ("turn.failed", "error"):
            return self._fail("engine")
        return []
