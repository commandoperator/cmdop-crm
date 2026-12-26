"""Qualified review host (G4) for live Nylas replies.

The host, not the request, knows where a source lives. Its trusted directory holds, outside the database and Git:

- `routes/<route_id>.json`: the route's tenant, project, mailbox, grant, region, mailbox address and current
  assignment UUID; `routes/<route_id>.lock`: an empty lock file that is never replaced.
- `sources/<source_id>.json`: the source's route, thread, anchor, peer address, subject and occurrence reference.

Only the functions below write them: `issue_assignment` (new UUID), `withdraw_assignment` (remove) and
`register_source`, each under an exclusive lock, so a withdrawal waits for in-flight holds and invalidates every ticket
issued under the old UUID.

`resolve()` re-reads the live thread on every Review and confirmation and accepts only when the anchor still yields the
registered source and target fingerprints and the thread holds no reply. A source registered with `policy="production"`
is re-read under the production policy of `production_source.production_anchor`: the anchor is again the latest
incoming message, the digest covers every message of the thread, so any new message, our own reply, a moved anchor or a
changed body makes the draft stale (409), never an outage. `hold()` performs no provider I/O: it takes a
shared lock, re-reads the route record and yields True only if the assignment UUID is unchanged and nobody with the
recipient's address asked not to be contacted (`consent`), keeping the lock until the CRM primary commit ends.
"""
from contextlib import contextmanager
import fcntl
from hmac import compare_digest
import json
import os
from pathlib import Path
import stat
import tempfile
from uuid import UUID, uuid4

from asgiref.sync import async_to_sync
from rest_framework.exceptions import APIException, PermissionDenied

from .consent import CLEAR, address_state
from .delivery import AdapterBinding
from .drafts import DraftUnavailable, ReplyTarget
from .nylas_health import read_key_file
from .nylas_source import (
    ProductionThread, SandboxSource, SourceUnavailable, _need, _read_selected_page, _source, reply_subject,
    sandbox_tls_transport,
)
from .review_host_config import ReviewHostConfig
from .selected_thread import _thread

_MAX_RECORD = 4096
_ROUTE = "crm.review-host.route.v1"
_SOURCE = "crm.review-host.source.v1"
_READS = 4
_POLICIES = ("sandbox", "production")


class ReviewHostUnavailable(APIException):
    """The provider or the host could not answer: not lost access. The sheet offers Try again."""
    status_code = 503
    default_detail = "Review unavailable."


class _Changed(RuntimeError):
    """The live anchor no longer matches what was registered, or the thread already holds a reply."""


def _deny():
    raise PermissionDenied("Mail source unavailable.")


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate")
        out[key] = value
    return out


def _private(info, owner_uid):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == owner_uid and info.st_nlink == 1
            and not info.st_mode & 0o077)


def _read_json(path, owner_uid, schema):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not (_private(info, owner_uid) and 0 < info.st_size <= _MAX_RECORD):
                return None
            raw = stream.read(_MAX_RECORD + 1)
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    return data if type(data) is dict and data.get("schema") == schema else None


def _write_json(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def _route_paths(config, route_id):
    base = config.directory / "routes"
    return base / f"{UUID(str(route_id))}.json", base / f"{UUID(str(route_id))}.lock"


@contextmanager
def _route_lock(config, route_id, mode, *, create=False):
    _, lock = _route_paths(config, route_id)
    flags = os.O_RDONLY | os.O_NOFOLLOW
    if create:
        lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags |= os.O_CREAT
    try:
        fd = os.open(lock, flags, 0o600)
    except OSError:
        _deny()
    try:
        info = os.fstat(fd)
        if not (_private(info, config.owner_uid) and info.st_size == 0):
            _deny()
        fcntl.flock(fd, mode)
        yield
    finally:
        os.close(fd)


# Operator functions. Only `register_production_source` is reached from a request, by the command that opens a reply
# (`inquiry_contacts.replying`): with facts of its own live read, under an assignment the operator issued before.

def issue_assignment(config, *, tenant_id, project_id, mailbox_id, route_id, grant_id, region,
                     mailbox_email, workers=()) -> UUID:
    """Issue or reissue the route's assignment. Every ticket issued under an earlier UUID stops confirming.

    `workers` are the worker occurrence IDs the operator authorizes to dispatch under this assignment.
    """
    workers = sorted(str(UUID(str(worker))) for worker in workers)
    record, _ = _route_paths(config, route_id)
    assignment = uuid4()
    with _route_lock(config, route_id, fcntl.LOCK_EX, create=True):
        _write_json(record, {
            "schema": _ROUTE, "tenant": str(tenant_id), "project": str(project_id), "mailbox": str(mailbox_id),
            "route": str(route_id), "grant": grant_id, "region": region, "mailbox_email": mailbox_email,
            "assignment": str(assignment), "workers": workers,
        })
    return assignment


def withdraw_assignment(config, *, route_id):
    """Remove the route's assignment after in-flight holds end."""
    record, _ = _route_paths(config, route_id)
    with _route_lock(config, route_id, fcntl.LOCK_EX):
        record.unlink(missing_ok=True)


def register_source(config, *, source_id, route_id, thread_id, parent_id, peer_email, subject, occurrence_ref,
                    policy="sandbox"):
    """Record where one admitted source lives. The request never supplies these coordinates.

    `policy` is "sandbox" (the first Sandbox shape) or "production" (the latest incoming message of a polled
    thread); the host re-reads the thread under the same policy that admitted it.
    """
    if policy not in _POLICIES:
        raise ValueError("Unknown source policy.")
    path = config.directory / "sources" / f"{UUID(str(source_id))}.json"
    record = {
        "schema": _SOURCE, "source": str(source_id), "route": str(route_id), "thread": thread_id,
        "parent": parent_id, "peer": peer_email, "subject": subject, "occurrence": occurrence_ref,
    }
    if policy != "sandbox":
        record["policy"] = policy
    with _route_lock(config, route_id, fcntl.LOCK_EX):
        _write_json(path, record)


def register_production_source(config, read, *, source_id):
    """Register a source admitted by `read_production_source` (a `ProductionRead`) under the production policy."""
    from .nylas_source import ProductionSource
    spec = read.spec
    if type(spec) is not ProductionSource:
        raise ValueError("Not a production source.")
    register_source(config, source_id=source_id, route_id=spec.route_id, thread_id=spec.thread_id,
                    parent_id=spec.parent_id, peer_email=spec.peer_email, subject=spec.subject,
                    occurrence_ref=spec.occurrence_ref, policy="production")


class NylasReviewHost:
    """`resolve(initial, revision_id)` for SelectedReviewView and SelectedConfirmationView."""

    def __init__(self, config: ReviewHostConfig, *, transport_factory=sandbox_tls_transport):
        if type(config) is not ReviewHostConfig:
            raise ValueError("Invalid review host configuration.")
        self.config = config
        self.transport_factory = transport_factory

    def _route(self, route_id):
        record, _ = _route_paths(self.config, route_id)
        return _read_json(record, self.config.owner_uid, _ROUTE)

    def assigned(self, thread):
        """Whether the operator's current assignment names exactly this mailbox of this project."""
        route = self._route(thread.route_id)
        return route is not None and all(route.get(key) == value for key, value in {
            "tenant": str(thread.tenant_id), "project": str(thread.project_id), "mailbox": str(thread.binding.mailbox_id),
            "route": str(thread.route_id), "grant": thread.grant_id, "region": thread.region,
            "mailbox_email": thread.mailbox_email}.items())

    def _coordinates(self, initial):
        route = self._route(initial.route_id)
        source = _read_json(self.config.directory / "sources" / f"{initial.source_id}.json",
                            self.config.owner_uid, _SOURCE)
        if (route is None or source is None
                or route.get("tenant") != str(initial.tenant_id) or route.get("project") != str(initial.project_id)
                or route.get("mailbox") != str(initial.mailbox_id) or route.get("route") != str(initial.route_id)
                or source.get("source") != str(initial.source_id) or source.get("route") != str(initial.route_id)
                or source.get("occurrence") != initial.occurrence_ref):
            _deny()
        try:
            assignment = UUID(route["assignment"])
            policy = source.get("policy", "sandbox")
            _need(policy in _POLICIES)
            binding = AdapterBinding(initial.mailbox_id, initial.incarnation, initial.binding_generation,
                                     "nylas", self._physical_ref(initial))
            if policy == "production":
                thread = ProductionThread(
                    binding=binding, tenant_id=initial.tenant_id, project_id=initial.project_id,
                    route_id=initial.route_id, region=route["region"], grant_id=route["grant"],
                    mailbox_email=route["mailbox_email"], thread_id=source["thread"])
                return assignment, thread, source
            spec = SandboxSource(
                binding=AdapterBinding(initial.mailbox_id, initial.incarnation, initial.binding_generation,
                                       "nylas", self._physical_ref(initial)),
                tenant_id=initial.tenant_id, project_id=initial.project_id, route_id=initial.route_id,
                region=route["region"], grant_id=route["grant"], mailbox_email=route["mailbox_email"],
                peer_email=source["peer"], thread_id=source["thread"], parent_id=source["parent"],
                subject=source["subject"], occurrence_ref=source["occurrence"])
        except (KeyError, TypeError, ValueError, SourceUnavailable):
            _deny()
        return assignment, spec, source

    @staticmethod
    def _physical_ref(initial):
        from .models import Mailbox
        from .registry import ALIAS
        ref = Mailbox.objects.using(ALIAS).filter(pk=initial.mailbox_id).values_list("physical_ref", flat=True).first()
        if not ref:
            _deny()
        return ref

    def _verify(self, initial):
        """Live re-read; returns (assignment, route_id, target) or raises the mapped refusal."""
        assignment, spec, source = self._coordinates(initial)
        production = type(spec) is ProductionThread
        try:
            key = read_key_file(str(self.config.key_file))
        except Exception:
            raise ReviewHostUnavailable() from None
        left = [_READS]

        async def reserve():
            if left[0] <= 0:
                return False
            left[0] -= 1
            return True

        async def current():
            route = self._route(spec.route_id)
            return route is not None and route.get("assignment") == str(assignment)

        def project(page, spec_, folders, now):
            rows = page.get("data")
            _need(type(rows) is list)
            if production:
                return project_production(page, spec_, folders, now)
            anchors = [row for row in rows if type(row) is dict and row.get("id") == spec_.parent_id]
            try:
                # A deleted, archived or rewritten anchor no longer qualifies: the draft changed, not an outage.
                evidence = _source({"data": anchors}, spec_, folders, now, max_age=None)
            except SourceUnavailable:
                raise _Changed() from None
            if not (compare_digest(evidence.source_sha256, initial.source_sha256)
                    and compare_digest(evidence.target_sha256, initial.provider_target_sha256)):
                raise _Changed()
            messages = _thread(page, spec_, folders, now, source_sha256=initial.source_sha256,
                               target_sha256=initial.provider_target_sha256)
            if len(messages) != 1:
                raise _Changed()
            return evidence

        def project_production(page, thread, folders, now):
            from .production_source import production_anchor
            try:
                # Our own reply (NotOwed), a newer message, a moved or rewritten anchor: the draft changed.
                spec_, evidence = production_anchor(page, thread, folders, now)
            except SourceUnavailable:
                raise _Changed() from None
            if not (compare_digest(evidence.source_sha256, initial.source_sha256)
                    and compare_digest(evidence.target_sha256, initial.provider_target_sha256)
                    and spec_.parent_id == source["parent"] and spec_.peer_email == source["peer"]
                    and spec_.subject == source["subject"] and spec_.occurrence_ref == source["occurrence"]
                    and spec_.occurrence_ref == initial.occurrence_ref):
                raise _Changed()
            return spec_, evidence

        try:
            evidence = async_to_sync(_read_selected_page)(
                spec, key=key, transport_factory=self.transport_factory, current=current,
                reserve_read=reserve, project=project)
        except _Changed:
            raise DraftUnavailable() from None
        except SourceUnavailable:
            route = self._route(spec.route_id)
            if route is None or route.get("assignment") != str(assignment):
                _deny()
            raise ReviewHostUnavailable() from None
        if production:
            spec, evidence = evidence
            subject = reply_subject(spec.subject)
        else:
            subject = "Re: " + spec.subject
        target = ReplyTarget(initial.source_id, initial.source_context_sha256, (spec.peer_email,), (), (),
                             subject, evidence.target)
        if target.nylas.fingerprint(to=target.to, cc=(), bcc=(), subject=target.subject) != \
                initial.provider_target_sha256:
            raise DraftUnavailable()

        # Last, after the provider's answer: the person may have asked not to be contacted since the reply was opened.
        if address_state(tenant_id=initial.tenant_id, address=spec.peer_email) != CLEAR:
            raise DraftUnavailable()
        return assignment, spec.route_id, target

    def _hold(self, initial, route_id, assignment, target):
        @contextmanager
        def hold():
            with _route_lock(self.config, route_id, fcntl.LOCK_SH):
                route = self._route(route_id)
                # The effect (a confirmation, the one send) comes right after this answer.
                yield (route is not None and route.get("assignment") == str(assignment)
                       and all(address_state(tenant_id=initial.tenant_id, address=to) == CLEAR for to in target.to))
        return hold

    def resolve(self, initial, revision_id):
        from .review_api import SelectedReviewBinding
        assignment, route_id, target = self._verify(initial)
        return SelectedReviewBinding(assignment_id=assignment, target=target, hold=self._hold(initial, route_id, assignment, target))

    def provider_route(self, route_id):
        """The send worker's provider coordinates for a route: (grant, region) from the private route record, or None.

        Coordinates only; every dispatch still passes `resolve_worker` (assignment, live re-read, authorized worker).
        """
        try:
            with _route_lock(self.config, route_id, fcntl.LOCK_SH):
                route = self._route(route_id)
        except PermissionDenied:
            return None
        if route is None or type(route.get("grant")) is not str or route.get("region") not in ("us", "eu"):
            return None
        return route["grant"], route["region"]

    def resolve_worker(self, scope):
        """The worker host (G5): the same assignment, the same live re-read, and an operator-authorized worker.

        Declines (None) instead of raising, so a lost assignment never reads as an outage to the worker.
        """
        from .registry import MailUnavailable, resolve_authority
        from .worker_assignment import SelectedWorkerBinding
        try:
            initial = resolve_authority(user_id=scope.actor_id, source_id=scope.source_id, purpose="send")
        except MailUnavailable:
            return None
        route = self._route(initial.route_id)
        if (initial.tenant_id != scope.tenant_id or initial.project_id != scope.project_id or route is None
                or str(scope.worker_id) not in (route.get("workers") or [])):
            return None
        try:
            assignment, route_id, target = self._verify(initial)
        except (PermissionDenied, DraftUnavailable, ReviewHostUnavailable):
            return None
        return SelectedWorkerBinding(scope=scope, assignment_id=assignment, target=target,
                                     hold=self._hold(initial, route_id, assignment, target))


def review_urlpatterns(config):
    """Draft save, review, confirmation and receipt for a qualified host; mounted only from the typed trusted setting."""
    from django.urls import path
    from .review_api import SelectedConfirmationView, SelectedDraftSaveView, SelectedReviewView
    from .source_api import SelectedReceiptView

    host = NylasReviewHost(config)
    base = "tenants/<uuid:tenant_id>/projects/<uuid:project_id>/inquiries/<uuid:source_id>/"
    return [
        path(base + "draft/revisions/", SelectedDraftSaveView.as_view(host=host), name="crm-selected-draft-save"),
        path(base + "review/", SelectedReviewView.as_view(host=host), name="crm-selected-review"),
        path(base + "confirm/", SelectedConfirmationView.as_view(host=host), name="crm-selected-confirm"),
        path(base + "receipts/<uuid:intent_id>/", SelectedReceiptView.as_view(), name="crm-selected-receipt"),
    ]


def mounted_review_urlpatterns():
    from django.conf import settings
    config = getattr(settings, "CRM_MAIL_REVIEW_HOST", None)
    return review_urlpatterns(config) if type(config) is ReviewHostConfig else []
