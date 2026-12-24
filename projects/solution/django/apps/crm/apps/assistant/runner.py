"""Which runner starts and stops engine processes on this server.

`CRM_ASSISTANT_RUNNER` names a runner class by dotted path. Unset means the assistant is unavailable here, and
every read says so explicitly; nothing falls back to another engine or a hosted model. A runner gets only run ids.
It reads what it needs through `services.run_input` and writes back only through `services.record`.
"""
import logging
from functools import lru_cache

from django.conf import settings
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)


class Runner:
    engine = "claude"
    # True: a worker outside this process takes the runs (queue.py).
    queued = False

    def ready(self):
        """Can a question be answered now?"""
        return True

    def start(self, run_id):
        """Start one engine process for this run. Called after the run is committed."""
        raise NotImplementedError

    def stop(self, run_id):
        """Kill the run's process if it is still running. The runner then records `done` with `stopped`."""
        raise NotImplementedError


@lru_cache(maxsize=4)
def _load(path):
    runner = import_string(path)()
    if not isinstance(runner, Runner) or runner.engine not in ("claude", "codex"):
        raise TypeError("CRM_ASSISTANT_RUNNER must name a Runner for claude or codex.")
    return runner


def configured():
    """The configured runner, or None when the assistant is unavailable on this server.

    A runner that cannot be built from its settings makes the assistant unavailable; it never turns every read into an
    error. The reason goes to the log, not to the person.
    """
    path = getattr(settings, "CRM_ASSISTANT_RUNNER", None)
    if not path:
        return None
    try:
        return _load(path)
    except Exception:
        logger.exception("Assistant runner %s is misconfigured; the assistant is unavailable.", path)
        return None
