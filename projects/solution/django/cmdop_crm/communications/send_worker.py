"""The mail send worker. One confirmed intent at a time, through the selected worker host (G5).

`send_next` takes the oldest queued intent it may send that was confirmed under a selected assignment and still has time before its
dispatch deadline, and hands it to `delivery.execute_selected_once`. That path claims, re-checks the assignment, the
live thread and the reviewed revision at every phase, and calls the provider at most once within the bounded deadline.
It never resends: a timeout, a refusal or a lost assignment holds the attempt as unknown or stale, and only a queued
intent is ever claimed.

`reconcile_next` reads the Sent folder back for one accepted or unknown attempt through `delivery.reconcile_once`, under
an independent receipt reader; a read never claims, never submits and never turns a failed read into "not sent".

The worker ID must be one the operator authorized on the route (`issue_assignment(..., workers=...)`); the receipt
reader is a separate person with only `receipt_read`. The provider key is the review host's key file. The only provider
requests that leave the process are this grant's send POST and its Sent read-back GET (`KeyedSendTransport`).
"""
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import httpx
from django.utils import timezone

from .delivery import AdapterBinding, execute_selected_once, reconcile_once
from .http_transport import ExchangeUnavailable
from .intents import IntentUnavailable
from .models import SendAttempt, SendIntent
from .nylas import ORIGINS, NylasAdapter
from .nylas_health import read_key_file
from .receipts import ReceiptUnavailable
from .registry import ALIAS
from .review_host import NylasReviewHost

# An accepted or unknown attempt is read back for this long after its claim; later it waits for the owner.
RECONCILE_WINDOW = timedelta(days=2)


@dataclass(frozen=True, slots=True)
class WorkerIdentity:
    """Process-pinned: from the worker's environment, never from a request or a job row."""
    worker_id: UUID
    receipt_reader_id: object

    def __post_init__(self):
        if type(self.worker_id) is not UUID or not self.worker_id.int or self.receipt_reader_id in (None, ""):
            raise ValueError("Invalid send worker identity.")


class KeyedSendTransport(httpx.AsyncBaseTransport):
    """Adds the key and passes only one grant's send POST and its Sent read-back GET to the regional origin."""

    def __init__(self, key, grant_id, region, inner):
        self._key, self._grant, self._host, self._inner = key, grant_id, httpx.URL(ORIGINS[region]).host, inner

    async def handle_async_request(self, request):
        base = "/v3/grants/" + self._grant + "/messages"
        url = request.url
        allowed = (url.scheme == "https" and url.host == self._host and "authorization" not in request.headers
                   and ((request.method == "POST" and url.path == base + "/send" and not url.query)
                        or (request.method == "GET" and url.path == base
                            and set(url.params) == {"fields", "thread_id", "in", "limit"})))
        if not allowed:
            raise httpx.TransportError("refused")
        request.headers["Authorization"] = "Bearer " + self._key.get_secret_value()
        return await self._inner.handle_async_request(request)

    async def aclose(self):
        await self._inner.aclose()


def _adapter(host, intent, transport_factory):
    route = host.provider_route(intent.source.route_id)
    if route is None:
        return None
    grant_id, region = route
    box = intent.source.mailbox
    key = read_key_file(host.config.key_file)

    def keyed():
        return KeyedSendTransport(key, grant_id, region, transport_factory())
    try:
        return NylasAdapter(binding=AdapterBinding(box.pk, box.incarnation, box.binding_generation, box.provider,
                                                   box.physical_ref),
                            grant_id=grant_id, region=region, submit_transport=keyed, read_transport=keyed)
    except ExchangeUnavailable:
        return None


# One that is refused now (its person asked not to be contacted, its thread changed) must not keep the others waiting.
LOOK_AHEAD = 5


def next_intents():
    """The oldest queued intents confirmed under a selected assignment, still inside their dispatch window."""
    return (SendIntent.objects.using(ALIAS).select_related("source__mailbox")
            .filter(state=SendIntent.State.QUEUED, selected_assignment_id__isnull=False,
                    dispatch_before__gt=timezone.now())
            .order_by("created_at", "pk")[:LOOK_AHEAD])


def send_next(*, host: NylasReviewHost, identity: WorkerIdentity, transport_factory):
    """At most one provider submit: the oldest intent that is not declined. Returns its state, or None when there was nothing to take."""
    outcome = None
    for intent in list(next_intents()):
        outcome = _send(intent, host=host, identity=identity, transport_factory=transport_factory)
        if outcome != "declined":
            break
    return outcome


def _send(intent, *, host, identity, transport_factory):
    adapter = _adapter(host, intent, transport_factory)
    if adapter is None:
        return "declined"
    try:
        result = execute_selected_once(intent_id=intent.pk, worker_id=identity.worker_id, host=host,
                                       receipt_reader_id=identity.receipt_reader_id, adapter=adapter)
    except IntentUnavailable:
        # Not claimed by this worker (lost assignment, closed admission, stale source): nothing was sent.
        return "declined"
    return "taken" if result is None else result.state


def reconcile_next(*, host: NylasReviewHost, identity: WorkerIdentity, transport_factory, limit=5):
    """Read back up to `limit` accepted or unknown attempts of this worker. Returns the observed states."""
    since = timezone.now() - RECONCILE_WINDOW
    attempts = (SendAttempt.objects.using(ALIAS).select_related("intent__source__mailbox")
                .filter(worker_id=identity.worker_id, claimed_at__gte=since, receipt_conflict=False)
                .filter(intent__state__in=(SendIntent.State.PENDING_PROVIDER, SendIntent.State.HELD))
                .exclude(hold_reason__in=(SendAttempt.HoldReason.STALE, SendAttempt.HoldReason.DEADLINE))
                .filter(io_authorized_at__isnull=False)
                .order_by("claimed_at", "pk")[:limit])
    states = []
    for attempt in attempts:
        adapter = _adapter(host, attempt.intent, transport_factory)
        if adapter is None:
            states.append("declined")
            continue
        try:
            receipt = reconcile_once(user_id=identity.receipt_reader_id, intent_id=attempt.intent_id,
                                     attempt_id=attempt.pk, adapter=adapter)
        except (ReceiptUnavailable, IntentUnavailable):
            states.append("declined")
            continue
        states.append(receipt.state)
    return states
