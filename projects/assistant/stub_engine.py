"""Stands in for the engine's program in tests: standard library only, no model. The question chooses what it does."""
import json
import os
import sys
import time
import urllib.error
import urllib.request

text = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
say = lambda **m: print(json.dumps(m), flush=True)  # noqa: E731
config = json.load(open(sys.argv[sys.argv.index("--mcp-config") + 1]))["mcpServers"]["crm"]
gate = config["url"].split("/internal/")[0]

# The shape of an engine's ordinary request.
NORMAL = {"model": "claude-sonnet-5-6", "max_tokens": 8000, "stream": True, "system": [{"type": "text", "text": "Rules", "cache_control": {"type": "ephemeral"}}],
          "metadata": {"user_id": "{\"device_id\":\"" + "0" * 64 + "\",\"account_uuid\":\"\"}"}, "thinking": {"type": "adaptive"},
          "tools": [{"name": "mcp__crm__read_focus", "description": "", "input_schema": {"type": "object", "properties": {"url": {"type": "string"}}}}],
          "messages": [{"role": "user", "content": "Who waits?"},
                       {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "mcp__crm__read_focus", "input": {"source": "any word"}}]},
                       {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [{"type": "text", "text": "Dakota"}]}]}]}


def ask(url, headers, body):
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as refused:
        return refused.code, ""


say(type="system", subtype="init", session_id="00000000-0000-4000-8000-000000000001",
    tools=["Bash"] if "FOREIGN" in text else ["mcp__crm__read_focus"])
if "HANG" in text:
    time.sleep(60)
if "CRASH" in text:
    sys.exit(3)
if "PROBE" in text:
    found = {"env": sorted(os.environ), "files": sorted(os.listdir(".")), "home": os.listdir(os.environ["HOME"]),
             "mode": oct(os.stat("mcp.json").st_mode & 0o777),
             "admin": ask(gate + "/admin/", {}, {})[0], "queue": ask(gate + "/internal/assistant/next/", config["headers"], {})[0],
             "other": ask(gate + "/provider/v1/files", {}, {})[0], "stranger": ask(gate + "/provider/v1/messages", {"x-api-key": "stranger", "Authorization": "Bearer stranger"}, NORMAL)[0]}
    say(type="assistant", message={"content": [{"type": "text", "text": json.dumps(found)}]})
else:
    say(type="stream_event", event={"type": "message_start", "message": {"model": "claude-sonnet-5-6", "usage": {}}})
    tool = ask(config["url"], config["headers"], {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "read_focus", "arguments": {}}})
    model = ask(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages", {"x-api-key": os.environ["ANTHROPIC_API_KEY"]}, NORMAL)
    say(type="assistant", message={"content": [{"type": "tool_use", "id": "t1", "name": "mcp__crm__read_focus"}]})
    say(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "t1"}]})
    say(type="assistant", message={"content": [{"type": "text", "text": f"tool {tool[0]} {tool[1]} model {model[0]} {model[1]}"}]})
say(type="result", subtype="success", usage={"input_tokens": 1, "output_tokens": 2})
