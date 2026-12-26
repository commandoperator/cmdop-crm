# The assistant's worker and gate. Build context: projects/.
# The engine is Claude Code for Linux from its maker's npm package: one version, checked against the digest npm publishes for it.
# A new version: change both lines, run try_engine.py with it, then build.
FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim AS engine
ARG CLAUDE_VERSION=2.1.355
ARG CLAUDE_SHA512=CSrXimA9mQr3AwlocgHq2Z0lIgEx23ISql434RXyrbVCVShcg5UWKJc0whjK9r5rrqsnTHjNV8lUPGOm6u+tjQ==
RUN python - <<'PY'
import base64, hashlib, io, os, tarfile, urllib.request
version, wanted = os.environ["CLAUDE_VERSION"], os.environ["CLAUDE_SHA512"]
name = "claude-code-linux-x64"
data = urllib.request.urlopen(f"https://registry.npmjs.org/@anthropic-ai/{name}/-/{name}-{version}.tgz", timeout=300).read()
if base64.b64encode(hashlib.sha512(data).digest()).decode() != wanted:
    raise SystemExit("the engine's package is not the one that was checked")
with tarfile.open(fileobj=io.BytesIO(data)) as package:
    found = [m for m in package.getmembers() if m.isfile() and m.name in ("package/claude", "package/bin/claude")]
    if len(found) != 1:
        raise SystemExit(f"no single program in the package: {package.getnames()}")
    with open("/claude", "wb") as program:
        program.write(package.extractfile(found[0]).read())
os.chmod("/claude", 0o555)
PY

FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
WORKDIR /worker
COPY assistant/worker.py assistant/gate.py assistant/request_rules.py ./
# Core's own adapter: the same rules on both sides of the queue.
COPY solution/django/cmdop_crm/crm/apps/assistant/adapters.py solution/django/cmdop_crm/crm/apps/assistant/events.py solution/django/cmdop_crm/crm/apps/assistant/tools.py engine/
COPY --from=engine /claude /opt/engine/claude
RUN touch engine/__init__.py && chmod -R a+rX /worker && python -c "import worker, gate"
USER 1000:1000
ENTRYPOINT []
CMD ["python", "-S", "-B", "/worker/worker.py"]
