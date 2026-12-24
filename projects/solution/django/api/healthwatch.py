"""Container health check of the serving process, which also ends one that stopped answering.

    healthwatch.py http://crm-django:8000/internal/web-health/

A uvicorn worker whose threads are stuck still accepts connections and never answers, and Docker only labels such a container
"unhealthy". So after three silent checks in a row this kills uvicorn; the container ends and its restart policy starts it
again. That needs `init: true`: without it uvicorn is process 1, which nothing inside the container can kill.

Any HTTP answer counts as alive, a 500 too: a restart does not repair a database. A refused connection means that uvicorn is
starting or gone, which Docker sees by itself. Standard library only; it never imports Django.
"""
import os
from pathlib import Path
import signal
import sys
import urllib.error
import urllib.request

MISSES = 3
WAIT = 5  # seconds


def answers(url, wait=WAIT):
    """True: an HTTP answer. False: silence. None: nobody listens."""
    # The Web's own requests say https as well: TLS ends at the edge.
    request = urllib.request.Request(url, headers={"X-Forwarded-Proto": "https"})
    try:
        with urllib.request.urlopen(request, timeout=wait) as response:
            response.read(1024)
        return True
    except urllib.error.HTTPError:
        return True
    except urllib.error.URLError as error:
        return None if isinstance(error.reason, ConnectionRefusedError) else False
    except OSError:
        return False


def servers(proc=Path("/proc")):
    """The uvicorn processes of this container, never process 1 and never this one."""
    found = []
    for entry in proc.iterdir():
        if entry.name.isdigit() and int(entry.name) not in (1, os.getpid()):
            try:
                words = (entry / "cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            if any(word.rsplit(b"/", 1)[-1] == b"uvicorn" for word in words[:3]):
                found.append(int(entry.name))
    return found


def check(url, memory, *, ask=answers, find=servers, kill=os.kill):
    """One check. Returns the exit code for Docker."""
    state = ask(url)
    if state is not False:
        memory.unlink(missing_ok=True)
        return 0 if state else 1
    try:
        missed = int(memory.read_text()) + 1
    except (OSError, ValueError):
        missed = 1
    if missed < MISSES:
        memory.write_text(str(missed))
        return 1
    memory.unlink(missing_ok=True)
    for process in find():
        print(f"no answer {missed} times: ending uvicorn {process}", flush=True)
        kill(process, signal.SIGKILL)
    return 1


if __name__ == "__main__":
    sys.exit(check(sys.argv[1], Path("/tmp/health.misses")))
