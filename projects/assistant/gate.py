"""The only address the assistant's worker reaches: three paths of the CRM, and two paths of the engine maker's API.

The engine shows the key of its run there; the gate knows the runs it has handed over, reads each request (request_rules.py), counts
its tokens and puts the business's provider key in. It follows no redirect, reaches no other host and logs a path, a status and the
reason of a refusal only. Standard library only.

Secrets: /run/secrets/assistant_provider_key. Environment: ASSISTANT_CRM (http://service:8000), ASSISTANT_CRM_HOST,
ASSISTANT_MODELS (the models this business pays for, with commas between).
"""
import http.client
import json
import os
import re
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from request_rules import Budget, No, Usage, check

PROVIDER = "api.anthropic.com"
CRM = re.compile(r"/internal/assistant/(?:next|mcp|runs/[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/events)/")
API = {"/provider/v1/messages": "/v1/messages", "/provider/v1/messages/count_tokens": "/v1/messages/count_tokens"}
CRM_LIMIT, API_LIMIT = 1024 * 1024, 8 * 1024 * 1024
TO_CRM = ("authorization", "content-type", "accept", "mcp-protocol-version", "mcp-session-id", "user-agent")
TO_API = ("content-type", "accept", "anthropic-version", "user-agent")
# Beta features the pinned engine really needs. Empty until then: every one is dropped.
BETAS = frozenset()
NEXT = "/internal/assistant/next/"
BACK = ("content-type", "retry-after", "mcp-session-id", "request-id")


def target(path):
    """`(kind, path)` for the few addresses that exist, else None. A query is allowed for the provider's own `beta` flag only."""
    if CRM.fullmatch(path):
        return "crm", path
    bare, _, query = path.partition("?")
    return ("api", API[bare] + (f"?{query}" if query else "")) if bare in API and query in ("", "beta=true") else None


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # one request, one connection: a stream ends when it closes
    server_version, sys_version = "gate", ""
    crm = crm_host = key = None
    models, budget = frozenset(), Budget()
    connect_api = staticmethod(lambda: http.client.HTTPSConnection(PROVIDER, 443, timeout=300, context=ssl.create_default_context()))

    def refuse(self, status, reason=None):
        if reason:
            print(f"refused: {reason}", flush=True)
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        found, length = target(self.path), self.headers.get("Content-Length", "")
        if found is None:
            return self.refuse(404)
        kind, path = found
        if not re.fullmatch(r"[0-9]{1,9}", length):
            return self.refuse(411)
        if int(length) > (CRM_LIMIT if kind == "crm" else API_LIMIT):
            return self.refuse(413)
        body = self.rfile.read(int(length))
        headers = {name: self.headers[name] for name in (TO_CRM if kind == "crm" else TO_API) if self.headers.get(name)}
        if kind == "crm":
            connection = http.client.HTTPConnection(*self.crm, timeout=60)
            headers |= {"Host": self.crm_host, "X-Forwarded-Proto": "https"}
        else:
            connection = self.connect_api()
            run_key, reserved = self.headers.get("x-api-key", ""), 0
            try:
                asked = check(body, self.models, counting=path.partition("?")[0].endswith("/count_tokens"))
                # Three bytes a token is more than any text here needs.
                reserved = len(body) // 3 + asked.get("max_tokens", 0)
                enough = self.budget.reserve(run_key, reserved)
            except No as no:
                return self.refuse(401 if str(no) == "unknown run" else 400, no)
            if not enough:
                return self.refuse(403, "the run used its tokens")
            headers["x-api-key"] = self.key
            betas = [b for b in re.split(r"\s*,\s*", self.headers.get("anthropic-beta", "")) if b in BETAS]
            if betas:
                headers["anthropic-beta"] = ",".join(betas)
        usage, started = Usage() if kind == "api" else None, False
        try:
            connection.request("POST", path, body, headers)
            answer = connection.getresponse()
            handed = answer.read(2_000_000) if path == NEXT and answer.status == 200 else None
            if handed is not None:
                self.remember(handed)
            self.send_response(answer.status if not 300 <= answer.status < 400 else 502)
            for name in BACK:
                if answer.getheader(name):
                    self.send_header(name, answer.getheader(name))
            self.end_headers()
            started = True
            if handed is not None:
                self.wfile.write(handed)
            elif not 300 <= answer.status < 400:
                while chunk := answer.read1(65536):
                    if usage:
                        usage.feed(chunk)
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (OSError, http.client.HTTPException):
            if not started:
                self.refuse(502)
        finally:
            connection.close()
            if usage:
                self.budget.settle(run_key, reserved, usage.total())

    def remember(self, handed):
        try:
            run = json.loads(handed)["run"]
            self.budget.open(run["key"], run["seconds"] + 60)
        except (ValueError, KeyError, TypeError):
            print("an unreadable run", flush=True)

    def log_request(self, code="-", size="-"):
        shown = "crm" if CRM.fullmatch(self.path) else self.path.partition("?")[0] if self.path.partition("?")[0] in API else "other"
        if code != 204 and shown != "crm" or str(code)[:1] in "45":
            print(f"{self.command} {shown} {int(code) if str(code).isdigit() else code}", flush=True)

    def log_message(self, *_):
        pass


def main():
    Gate.key = Path("/run/secrets/assistant_provider_key").read_text().strip()
    crm = urlsplit(os.environ["ASSISTANT_CRM"])
    Gate.crm, Gate.crm_host = (crm.hostname, crm.port or 80), os.environ.get("ASSISTANT_CRM_HOST") or crm.hostname
    Gate.models = frozenset(m for m in os.environ.get("ASSISTANT_MODELS", "").split(",") if re.fullmatch(r"claude-[a-z0-9-]{3,60}", m))
    if len(Gate.key) < 20 or crm.scheme != "http" or not Gate.models:
        sys.exit("The gate needs the provider key, ASSISTANT_CRM=http://service:port and ASSISTANT_MODELS")
    ThreadingHTTPServer(("0.0.0.0", 8080), Gate).serve_forever()


if __name__ == "__main__":
    main()
