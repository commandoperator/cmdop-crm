"""What the gate lets through to the provider's Messages API, and how many tokens one run may use.

The provider can itself carry text out: connected servers, web tools, pictures fetched by address. So a request is refused unless every
part of it is on a short list. A new field of a new engine is refused too, and its name is logged: somebody looks before it is allowed.
"""
import hashlib
import json
import re
import threading
import time

FIELDS = {"model", "messages", "max_tokens", "system", "tools", "tool_choice", "thinking", "output_config", "metadata", "stop_sequences",
          "stream", "cache_control"}
TOOL_FIELDS = {"name", "description", "input_schema", "type", "strict", "cache_control", "eager_input_streaming"}
BLOCKS = {
    "text": {"type", "text", "cache_control"},
    "tool_use": {"type", "id", "name", "input", "cache_control"},
    "tool_result": {"type", "tool_use_id", "content", "is_error", "cache_control"},
    "thinking": {"type", "thinking", "signature"},
    "redacted_thinking": {"type", "data"},
}
TOOL = re.compile(r"mcp__crm__[a-z_]{1,64}")
MAX_TOKENS = 16_000
RUN_TOKENS = 500_000  # the worker ends the answer at 400,000 with a clear text; this is the wall behind it
NAME = re.compile(r"[a-z_]{1,40}")
# What the engine says about itself in `metadata`: a device number made anew for each run, no account and no person.
DEVICE = {"device_id": re.compile(r"[0-9a-f]{64}"), "account_uuid": re.compile(r""), "cc_entrypoint": re.compile(r"[a-z-]{1,20}"),
          "session_id": re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")}


class No(Exception):
    """The request is refused. The text is ours and holds nothing of the request but a field's name."""


def _name(value):
    return value if isinstance(value, str) and NAME.fullmatch(value) else "?"


def _pairs(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise No("a field twice")  # two readers could take different ones
    return found


def _only(value, allowed, what):
    if not isinstance(value, dict):
        raise No(f"{what} is not an object")
    for key in value:
        if key not in allowed:
            raise No(f"{what} field {_name(key)}")


def _blocks(content, allowed, what):
    if isinstance(content, str):
        return
    if not isinstance(content, list):
        raise No(f"{what} content")
    for block in content:
        kind = block.get("type") if isinstance(block, dict) else None
        if not isinstance(kind, str) or kind not in allowed:
            raise No(f"{what} block {_name(kind)}")
        _only(block, BLOCKS[kind], f"{kind} block")
        if kind == "tool_result" and "content" in block:
            _blocks(block["content"], {"text"}, "tool result")
        if kind == "tool_use" and not (isinstance(block.get("name"), str) and TOOL.fullmatch(block["name"])):
            raise No("a foreign tool")


def _device(metadata):
    _only(metadata, {"user_id"}, "metadata")
    try:
        found = json.loads(metadata["user_id"], object_pairs_hook=_pairs)
    except (KeyError, TypeError, ValueError, RecursionError):
        raise No("metadata") from None
    _only(found, DEVICE, "metadata")
    for name, value in found.items():
        if not (isinstance(value, str) and DEVICE[name].fullmatch(value)):
            raise No(f"metadata {name}")


def check(raw, models, counting=False):
    """The parsed request, or No. The bytes themselves go on unchanged."""
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs)
    except (ValueError, RecursionError):
        raise No("not JSON") from None
    _only(body, FIELDS, "request")
    if body.get("model") not in models:
        raise No("model")
    if "metadata" in body:
        _device(body["metadata"])
    limit = body.get("max_tokens")
    if not (counting and limit is None) and (type(limit) is not int or not 0 < limit <= MAX_TOKENS):
        raise No("max_tokens")
    if not isinstance(body.get("messages"), list):
        raise No("messages")
    for message in body["messages"]:
        _only(message, {"role", "content"}, "message")
        if message.get("role") not in ("user", "assistant"):
            raise No("role")
        _blocks(message.get("content"), set(BLOCKS), "message")
    _blocks(body.get("system", ""), {"text"}, "system")
    tools = body.get("tools", [])
    if not isinstance(tools, list):
        raise No("tools")
    for tool in tools:
        _only(tool, TOOL_FIELDS, "tool")
        if tool.get("type") not in (None, "custom") or not (isinstance(tool.get("name"), str) and TOOL.fullmatch(tool["name"])):
            raise No("a foreign tool")
    return body


class Budget:
    """The runs whose key passed through this gate, and what each has used. A key it never saw opens nothing."""

    def __init__(self, tokens=RUN_TOKENS):
        self.tokens, self.runs, self.lock = tokens, {}, threading.Lock()

    @staticmethod
    def _mark(key):
        return hashlib.sha256(key.encode("utf-8", "replace")).digest()

    def open(self, key, seconds):
        now = time.monotonic()
        with self.lock:
            self.runs = {m: r for m, r in self.runs.items() if r[1] > now}
            self.runs[self._mark(key)] = [0, now + seconds]

    def reserve(self, key, tokens):
        """Set aside the most this request can cost, before it goes. True, or False when the run has had enough; No for a strange key."""
        with self.lock:
            run = self.runs.get(self._mark(key or ""))
            if run is None or run[1] <= time.monotonic():
                raise No("unknown run")
            if run[0] + tokens > self.tokens:
                return False
            run[0] += tokens
            return True

    def settle(self, key, reserved, used):
        with self.lock:
            run = self.runs.get(self._mark(key))
            if run is not None and used is not None:
                run[0] += used - reserved  # without a count in the answer the reserve stays spent


class Usage:
    """Reads the token counts out of an answer as it passes, streamed or whole."""

    def __init__(self):
        self.read, self.written, self.found, self.rest, self.whole = 0, 0, False, b"", b""

    def _take(self, usage):
        if not isinstance(usage, dict):
            return
        number = lambda name: usage[name] if type(usage.get(name)) is int and usage[name] > 0 else 0  # noqa: E731
        self.found = True
        self.read = max(self.read, sum(map(number, ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))))
        self.written = max(self.written, number("output_tokens"))

    def _line(self, line):
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            return
        if isinstance(event, dict):
            self._take(event.get("usage"))
            if isinstance(event.get("message"), dict):
                self._take(event["message"].get("usage"))

    def feed(self, chunk):
        if len(self.whole) < 4_000_000:
            self.whole += chunk
        *lines, self.rest = (self.rest + chunk).split(b"\n")
        for line in lines:
            if line.startswith(b"data:"):
                self._line(line[5:])

    def total(self):
        """Tokens in and out, or None when the answer never said."""
        if not self.found:
            self._line(self.whole)
        return self.read + self.written if self.found else None
