"""A stand-in for the engine CLI in tests. Standard library only; it never calls a model.

Usage: python stub_cli.py <mode> [the runner's own arguments...]. It writes what it got (arguments, environment,
working folder, stdin) to $HOME/last.json, then behaves by mode: a fixture name replays tests/fixtures/<mode>.jsonl
line by line; `hang` waits silently; `flood` writes without end; `silent-exit` exits 3 with no output.
"""
import json
import os
import sys
import time
from pathlib import Path

mode, args = sys.argv[1], sys.argv[2:]
stdin = sys.stdin.read()
Path(os.environ["HOME"], "last.json").write_text(json.dumps({
    "args": args, "env": dict(os.environ), "cwd": os.getcwd(), "stdin": stdin, "pid": os.getpid(),
    "workdir_files": sorted(os.listdir(os.getcwd())),
    "mcp": json.loads(Path("mcp.json").read_text()) if Path("mcp.json").exists() else None,
    "mcp_mode": oct(os.stat("mcp.json").st_mode & 0o777) if Path("mcp.json").exists() else None,
}))
if mode == "hang":
    time.sleep(60)
elif mode == "flood":
    while True:
        sys.stdout.write("x" * 65536)
        sys.stdout.flush()
elif mode == "silent-exit":
    sys.exit(3)
else:
    for line in (Path(__file__).parent / "fixtures" / f"{mode}.jsonl").read_text().splitlines():
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        time.sleep(0.01)
