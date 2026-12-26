"""The lead drafts worker (`leaddrafts`): a ready lead has its drafts within minutes.

Each pass drafts the ready leads of every project with an intake account (`prepare_lead_drafts`, the deployment's
`write` model chain) and the threads that owe a reply (their newest messages read live), then copies each new
Standard draft into the mailbox's Drafts folder, a thread's as a reply to the message answered. Nothing is sent.

Switches: CRM_LEAD_DRAFTS_ENABLED=1 turns drafting on; CRM_LEAD_DRAFTS_COPY=1 also makes the mailbox copies (owner,
2026-12-19). Anything else keeps the process idle; it still heartbeats. CRM_LEAD_DRAFTS_INTERVAL is 60 to 600 seconds.
Health: /tmp/leaddrafts.ok holds the time of the last good pass. Logs carry counts and reasons, never text or addresses.
"""
import logging
import os
import time
from datetime import timedelta
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db.models import F
from django.utils import timezone

from cmdop_crm.communications.models import ThreadDraft
from cmdop_crm.communications.production_drafts import (
    NotCopied, copy_thread_draft, copy_to_drafts, owed_threads, prepare_thread_drafts,
)
from cmdop_crm.communications.production_mail import ProviderBusy
from cmdop_crm.communications.registry import ALIAS, MailUnavailable
from cmdop_crm.crm.apps.sales.drafts import DRAFT_WINDOW, leads_to_draft, prepare_lead_drafts
from cmdop_crm.crm.apps.sales.models import IntakeActor, LeadDraft

from .mail_poll import read_key

log = logging.getLogger("crm.leaddrafts")
HEARTBEAT = Path("/tmp/leaddrafts.ok")


def run_once(*, copy, key=None, writer=None, transport_factory=None, now=None):
    """One pass; returns counts. A lead that fails is logged by kind and tried again on the next pass."""
    now = now or timezone.now()
    counts = {"drafted": 0, "threads": 0, "copied": 0, "skipped": 0, "failed": 0}
    projects = IntakeActor.objects.using(ALIAS).values_list("project__tenant_id", "project_id")
    for tenant_id, project_id in projects:
        for lead_id in leads_to_draft(project_id=project_id, now=now):
            try:
                prepare_lead_drafts(tenant_id=tenant_id, project_id=project_id, lead_id=lead_id, writer=writer)
                counts["drafted"] += 1
            except Exception as error:  # noqa: BLE001 - one lead never stops the pass
                counts["failed"] += 1
                log.warning("leaddrafts draft failed: %s", type(error).__name__)
    kwargs = {} if transport_factory is None else {"transport_factory": transport_factory}
    for source_id in owed_threads(now=now):
        try:
            prepare_thread_drafts(source_id=source_id, key=key, writer=writer, **kwargs)
            counts["threads"] += 1
        except NotCopied as skip:
            counts["skipped"] += 1
            log.info("leaddrafts thread not drafted: %s", skip.reason)
        except ProviderBusy:
            raise
        except Exception as error:  # noqa: BLE001 - one thread never stops the pass
            counts["failed"] += 1
            log.warning("leaddrafts thread draft failed: %s", type(error).__name__)
    if not copy:
        return counts
    # Newest first, and never a withheld Standard: a draft that cannot be copied does not hold the others back.
    pending = LeadDraft.objects.using(ALIAS).filter(provider_draft_id="", lead__received_at__gte=now - DRAFT_WINDOW
                                                    ).exclude(withheld__contains=["standard"])
    for row_id in pending.order_by("-id").values_list("id", flat=True)[:20]:
        try:
            copy_to_drafts(lead_draft_id=row_id, key=key, **kwargs)
            counts["copied"] += 1
        except NotCopied as skip:
            counts["skipped"] += 1
            log.info("leaddrafts not copied: %s", skip.reason)
        except ProviderBusy:
            raise
        except MailUnavailable:
            counts["failed"] += 1
            log.warning("leaddrafts provider refused a draft copy")
    threads = ThreadDraft.objects.using(ALIAS).filter(
        provider_draft_id="", created_at__gte=now - DRAFT_WINDOW, source_revision=F("source__source_revision"),
        source__complete=True).exclude(context_sha256="").exclude(withheld__contains=["standard"])
    for row_id in threads.order_by("-id").values_list("id", flat=True)[:20]:
        try:
            copy_thread_draft(thread_draft_id=row_id, key=key, **kwargs)
            counts["copied"] += 1
        except NotCopied as skip:
            counts["skipped"] += 1
            log.info("leaddrafts not copied: %s", skip.reason)
        except MailUnavailable:
            counts["failed"] += 1
            log.warning("leaddrafts provider refused a draft copy")
    return counts


class Command(BaseCommand):
    help = "Draft ready leads and copy the Standard draft into the brand mailbox's Drafts folder (never sends)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, once=False, **options):
        interval = int(os.environ.get("CRM_LEAD_DRAFTS_INTERVAL", "60"))
        if not 60 <= interval <= 600:
            raise ValueError("Lead drafts interval out of range")
        delay = interval
        while True:
            if os.environ.get("CRM_LEAD_DRAFTS_ENABLED") != "1":
                HEARTBEAT.write_text(str(int(time.time())))
                log.info("leaddrafts idle (disabled)")
            else:
                copy = os.environ.get("CRM_LEAD_DRAFTS_COPY") == "1"
                try:
                    counts = run_once(copy=copy, key=read_key())
                except ProviderBusy as busy:
                    delay = min(delay * 2, int(timedelta(minutes=30).total_seconds()))
                    log.warning("leaddrafts provider busy (%s), next try in %ss", busy.reason, delay)
                else:
                    delay = interval
                    HEARTBEAT.write_text(str(int(time.time())))
                    log.info("leaddrafts ok %s", " ".join(f"{k}={v}" for k, v in counts.items()))
            if once:
                return
            time.sleep(delay)
