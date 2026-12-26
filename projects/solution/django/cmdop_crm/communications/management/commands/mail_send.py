"""The mail send worker process (`mailsend`). One confirmed intent at a time; off unless switched on.

Kill switch: CRM_MAILSEND_ENABLED=1 turns sending on; anything else keeps the process idle (it still heartbeats). The
route's own switch (`route.send_enabled`) and the deployment's effect admission are checked again inside every
dispatch, so this variable alone never sends anything.

Identity (when enabled): CRM_MAILSEND_WORKER_ID, the worker UUID the operator authorized on the route, and
CRM_MAILSEND_RECEIPT_READER, the separate person who may only read receipts. The review host (`CRM_MAIL_REVIEW_HOST`)
supplies the provider coordinates and key. Without any of them the process stays idle and says why, by name only.
Health: /tmp/mailsend.ok holds the time of the last good tick. Logs carry states and counts, never addresses or text.
"""
import logging
import os
import time
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand

from cmdop_crm.communications.nylas_source import sandbox_tls_transport
from cmdop_crm.communications.review_host import NylasReviewHost
from cmdop_crm.communications.review_host_config import ReviewHostConfig
from cmdop_crm.communications.send_worker import WorkerIdentity, reconcile_next, send_next

log = logging.getLogger("crm.mailsend")
HEARTBEAT = "/tmp/mailsend.ok"


def worker_setup(environ=os.environ, *, transport_factory=sandbox_tls_transport):
    """(host, identity) when sending is switched on and fully configured; otherwise (None, reason)."""
    if environ.get("CRM_MAILSEND_ENABLED") != "1":
        return None, "disabled"
    config = getattr(settings, "CRM_MAIL_REVIEW_HOST", None)
    if type(config) is not ReviewHostConfig:
        return None, "no review host"
    try:
        reader = environ.get("CRM_MAILSEND_RECEIPT_READER", "").strip()
        identity = WorkerIdentity(UUID(environ.get("CRM_MAILSEND_WORKER_ID", "")),
                                  get_user_model()._meta.pk.to_python(reader) if reader else None)
    except (ValueError, ValidationError):
        return None, "no worker identity"
    return (NylasReviewHost(config, transport_factory=transport_factory), identity), None


def tick(environ=os.environ, *, transport_factory=sandbox_tls_transport):
    """One pass: at most one send, then up to five read-backs. Returns a small report of states and counts."""
    ready, reason = worker_setup(environ, transport_factory=transport_factory)
    if ready is None:
        return {"idle": reason}
    host, identity = ready
    sent = send_next(host=host, identity=identity, transport_factory=transport_factory)
    read = reconcile_next(host=host, identity=identity, transport_factory=transport_factory)
    return {"send": sent or "none", "readback": ",".join(read) or "none"}


class Command(BaseCommand):
    help = "Send confirmed replies, one at a time, and read their Sent copies back (off unless switched on)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, once=False, **options):
        interval = int(os.environ.get("CRM_MAILSEND_INTERVAL", "15"))
        if not 5 <= interval <= 300:
            raise ValueError("Mail send interval out of range")
        while True:
            report = tick()
            with open(HEARTBEAT, "w") as beat:
                beat.write(str(int(time.time())))
            log.info("mailsend %s", " ".join(f"{k}={v}" for k, v in report.items()))
            if once:
                return
            time.sleep(interval)
