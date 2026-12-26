"""Poll the bound production mailboxes every interval. Read only.

Kill switch: CRM_MAILPOLL_ENABLED=1 turns polling on; anything else keeps the process idle (it still heartbeats).
Backoff on 429/5xx/network errors doubles from the interval up to 30 minutes and resets after a good poll.
Health: /tmp/mailpoll.ok holds the time of the last successful bounded poll (or of the last idle tick).
A failed --once exits nonzero. A daemon retries without advancing the heartbeat.
"""
import logging
import os
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from uuid import UUID

from asgiref.sync import async_to_sync
from django.core.management.base import BaseCommand, CommandError
from pydantic import SecretStr

from cmdop_crm.communications.production_mail import (
    SKIPPED_FOLDERS, SORTED_AWAY,
    Absence, ProviderBusy, WrongGrant, leave_inbox, list_inbox_threads, poll_routes, record_thread, require_poll_route,
    thread_facts, thread_hash,
)
from cmdop_crm.communications.provider_targets import canonical_digest
from cmdop_crm.communications.registry import MailUnavailable
from cmdop_crm.extension import CrmExtension

log = logging.getLogger("crm.mailpoll")
HEARTBEAT = Path("/tmp/mailpoll.ok")
MAX_BACKOFF = 1800


def read_key(path=Path("/run/secrets/nylas_api_key")):
    listed = CrmExtension.current_or_none()  # in another project the key comes with the listing; a missing one stops the command
    value = path.read_text().strip() if listed is None else listed.secret("CRM_NYLAS_API_KEY")
    if not 0 < len(value) <= 4096 or not all(32 < ord(c) < 127 for c in value):
        raise ValueError("Unusable provider key")
    return SecretStr(value)


def _summary(counts):
    return " ".join(f"{key}={value}" for key, value in counts.items())


@dataclass
class _RetryOrder:
    """Remember only which route went first on the last rate-limited pass."""
    after: UUID | None = None

    def begin(self, boxes):
        after, self.after = self.after, None
        if after is None:
            return boxes
        # Use current routes even if the previous one disappeared or the query order changed.
        return sorted(boxes, key=lambda box: (box.route_id <= after, box.route_id))


def poll_once(*, key, since, pages, transport_factory=None, retry_order=None, absent=None):
    """One pass over every bound mailbox; returns counts only. `absent` remembers, between passes, what each complete read did not show."""
    boxes, invalid = poll_routes()
    if retry_order is not None:
        boxes = retry_order.begin(boxes)
    counts = {"mailboxes": invalid, "pages": 0, "threads": 0, "new": 0, "updated": 0, "same": 0,
              "skipped": 0, "not_recorded": 0, "failed_mailboxes": invalid, "older": 0}
    kwargs = {} if transport_factory is None else {"transport_factory": transport_factory}
    failure = None
    if invalid or not boxes:
        log.warning("mailpoll routes usable=%d invalid=%d", len(boxes), invalid)
        failure = MailUnavailable()
    for box in boxes:
        counts["mailboxes"] += 1
        before, seen, complete = counts["not_recorded"], set(), []
        try:
            async_to_sync(list_inbox_threads)(
                box, key=key, since=since, pages=pages,
                on_page=partial(_record_page, box, since, counts, {}, counts["pages"], seen),
                on_end=lambda: complete.append(True), **kwargs,
            )
            if counts["not_recorded"] != before:
                # Finish healthy rows before reporting that this mailbox missed a thread.
                raise MailUnavailable()
            if complete and absent is not None:
                asked = leave_inbox(box, key, seen, absent.setdefault(box.route_id, Absence()), since, **kwargs)
                if any(asked.values()):
                    # Not a "mailpoll ..." line: the operator's health check takes an unknown one for a failure.
                    log.info("absent from the inbox list: left=%(left)d still=%(still)d unclear=%(unclear)d", asked)
                if asked["still"]:
                    # The list hid what the mailbox has in its Inbox. This line is for the health check.
                    log.warning("mailpoll inbox list incomplete: %d conversations it did not show are in the Inbox", asked["still"])
        except (MailUnavailable, ProviderBusy) as exc:
            counts["failed_mailboxes"] += 1
            # A single grant can fail while others work. A shared rate limit ends this pass immediately.
            if isinstance(exc, ProviderBusy) and exc.reason == "429":
                if retry_order is not None:
                    # Advance past the first route. Advancing past the *last* would always
                    # favor the same mailbox if just one request succeeds before each 429.
                    retry_order.after = boxes[0].route_id
                failure = exc
                break
            if failure is None:
                failure = exc
    if failure is not None:
        # Keep the old heartbeat and back off after any incomplete pass.
        # Invalid routes already count as failed. A shared 429 can leave
        # other usable routes untouched, outside both existing counters.
        counts.update(invalid_routes=invalid, deferred_routes=len(boxes) + invalid - counts["mailboxes"])
        log.warning("mailpoll partial %s", _summary(counts))
        raise failure
    return counts


def _record_page(box, since, counts, observed, pages_before_mailbox, seen, threads):
    require_poll_route(box)
    counts["pages"] += 1
    page = counts["pages"] - pages_before_mailbox
    wrong_grant = invalid_thread = False
    new_before = counts["new"]
    sorting = {"left out": Counter(), "kept for a named address": Counter()}
    for thread in threads:
        counts["threads"] += 1
        try:
            facts = thread_facts(thread, box, since)
        except MailUnavailable as error:
            counts["not_recorded"] += 1
            if isinstance(error, WrongGrant):
                wrong_grant = True
            else:
                invalid_thread = True
            continue
        # A row the CRM leaves out is still in the Inbox.
        seen.add(thread.get("id"))
        gmail = set() if SKIPPED_FOLDERS.intersection(thread["folders"]) else SORTED_AWAY.intersection(thread["folders"])
        if gmail or facts is None:
            sorting["left out" if facts is None else "kept for a named address"][min(gmail).removeprefix("CATEGORY_").lower() if gmail else "other"] += 1
        if facts is None:
            counts["skipped"] += 1
            continue
        # A cursor may repeat an older snapshot. For equal seconds prefer the fuller row, then
        # the first message list seen at that size. Identical IDs still allow flag updates.
        # Remember a digest per thread only for this pass, so the next poll can see replacements.
        size = len(facts.message_ids)
        messages = canonical_digest(facts.message_ids)
        previous = observed.get(facts.thread_id)
        if previous is not None:
            latest, count, digest = previous
            if facts.latest == latest and (size < count or (size == count and messages != digest)):
                counts["older"] += 1
                continue
        try:
            outcome = record_thread(box, facts)
            counts[outcome] += 1
            if outcome != "older":
                observed[facts.thread_id] = (facts.latest, size, messages)
        except MailUnavailable:
            counts["not_recorded"] += 1
            log.warning("mailpoll thread not recorded: %s", thread_hash(facts.thread_id))

    if any(sorting.values()):
        # Numbers and Gmail's own word only. Not a "mailpoll ..." line either.
        log.info("inbox sorting: %s", "; ".join(f"{what} " + " ".join(f"{name}={n}" for name, n in sorted(found.items())) for what, found in sorting.items() if found))
    if invalid_thread:
        log.warning("mailpoll inbox page=%d failed (invalid thread)", page)
    if wrong_grant:
        log.warning("mailpoll inbox page=%d failed (wrong grant)", page)
        # The page mixed mailbox identities. Do not follow its cursor.
        raise MailUnavailable()
    return counts["new"] > new_before


class Command(BaseCommand):
    help = "Poll bound production mailboxes for new Inbox threads (read only)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run one tick and exit nonzero on an incomplete poll.")

    def handle(self, *args, once=False, **options):
        interval = int(os.environ.get("CRM_MAILPOLL_INTERVAL", "300"))
        pages = int(os.environ.get("CRM_MAILPOLL_PAGES", "4"))
        since = datetime.fromisoformat(os.environ["CRM_MAILPOLL_CUTOVER"]).astimezone(timezone.utc)
        if not 60 <= interval <= 3600 or not 1 <= pages <= 10:
            raise ValueError("Mail poll interval or page limit out of range")
        delay = interval
        retry_order, absent = _RetryOrder(), {}
        while True:
            if os.environ.get("CRM_MAILPOLL_ENABLED") != "1":
                HEARTBEAT.write_text(str(int(time.time())))
                log.info("mailpoll idle (disabled)")
            else:
                try:
                    counts = poll_once(key=read_key(), since=since, pages=pages, retry_order=retry_order, absent=absent)
                except (ProviderBusy, MailUnavailable) as failure:
                    if once:
                        raise CommandError("Inbox poll incomplete.") from None
                    delay = min(delay * 2, MAX_BACKOFF)
                    if isinstance(failure, ProviderBusy):
                        log.warning("mailpoll provider busy (%s), next try in %ss", failure.reason, delay)
                    else:
                        log.error("mailpoll incomplete, next try in %ss", delay)
                else:
                    delay = interval
                    HEARTBEAT.write_text(str(int(time.time())))
                    log.info("mailpoll ok %s", _summary(counts))
            if once:
                return
            time.sleep(delay)
