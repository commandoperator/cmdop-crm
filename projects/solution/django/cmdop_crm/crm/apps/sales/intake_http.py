"""The live path for new leads: one signed POST from the business's own site backend.

It runs in a process of its own (`api.settings.production_intake`) on a private network, with a database role that may
only hand a lead to its one project and reads no table. No browser, visitor or public route reaches it.

    POST /intake/v1/lead            {"key", "receivedAt", "source", ...}   201 stored · 200 already known
    X-CRM-Key: <key id>             409 the key exists with other content   422 the content is wrong: a person looks
    X-CRM-Time: <unix seconds>      401 the signature or the clock is wrong: stop and alarm
    X-CRM-Signature: <hex>          413 too long · 503 try again later
    POST /intake/v1/erase           {"key"}: the person's account is gone. 202 asked · 200 asked before

The signature is HMAC-SHA256 over `v1`, the key id, the time, the method, the path and the raw body, each but the body followed by
a line feed. Size and signature are checked before the JSON is read. A lead is fixed when it arrives: the same key again
is the same lead, so a repeat is safe and needs no memory of requests. An erase request deletes nothing here: a person carries it
out. It never says whether the key has a lead, and the key takes no lead any more.
"""
from datetime import datetime, timedelta
import hmac
import json
import logging
import re
import time

from django.db import DatabaseError, IntegrityError, connection, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from cmdop_crm.conf import setting
from cmdop_crm.access.services import AccessUnavailable

from .intake_keys import sign
from .services import APPLIED, CommandConflict, record_intake, request_erasure

log = logging.getLogger("crm.intake")
LIMIT = 64 * 1024
CLOCK = 300  # seconds
LEAD_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9:._-]{2,199}")
# The name in the request and record_intake's own.
TEXTS = {"source": "source", "form": "form", "name": "name", "email": "email", "phone": "phone", "company": "company",
         "message": "message", "contactChannel": "contact_channel", "contactHandle": "contact_handle"}
FIELDS = {"key", "receivedAt", "adConsent", "details", *TEXTS}


def _signed(request, body):
    key_id, at = request.headers.get("X-CRM-Key", ""), request.headers.get("X-CRM-Time", "")
    given = request.headers.get("X-CRM-Signature", "")
    secret = setting("CRM_INTAKE_KEYS").get(key_id)
    # An unknown key does the same work as a known one.
    wanted = sign(secret or b"\0" * 32, key_id, at, request.method, request.path, body)
    if not hmac.compare_digest(wanted.encode(), given.encode()) or secret is None or not re.fullmatch(r"[0-9]{1,12}", at):
        return "signature", ""
    drift = int(time.time()) - int(at)
    return ("clock", drift) if abs(drift) > CLOCK else (None, key_id)


def _once(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a name twice")
    return found


def _lead(body):
    row = json.loads(body.decode("utf-8"), object_pairs_hook=_once)
    if not isinstance(row, dict) or set(row) - FIELDS:
        raise ValueError("unknown fields")
    if not isinstance(row.get("key"), str) or not LEAD_KEY.fullmatch(row["key"]) or not row.get("source"):
        raise ValueError("key and source are required")
    texts = {ours: row.get(theirs, "") for theirs, ours in TEXTS.items()}
    if any(not isinstance(v, str) for v in texts.values()) or not isinstance(row.get("receivedAt"), str):
        raise ValueError("a text is not a text")
    received = datetime.fromisoformat(row["receivedAt"])
    if timezone.is_naive(received) or received > timezone.now() + timedelta(seconds=CLOCK):
        raise ValueError("receivedAt needs a time zone and is not in the future")
    if row.get("adConsent") is not None and type(row["adConsent"]) is not bool:
        raise ValueError("adConsent is true, false or null")
    details = row.get("details", {})
    if not isinstance(details, dict) or any(not isinstance(v, str) for v in details.values()):
        raise ValueError("details are named texts")
    return dict(intake_key=row["key"], received_at=received, ad_consent=row.get("adConsent"), details=details, **texts)


def _answer(status, outcome, lead_key="", **facts):
    # The key names a row in the sender's own system. Nothing the person wrote goes into the log.
    log.log(logging.INFO if status < 400 else logging.WARNING, "lead intake %s %s %s %s", status, outcome, lead_key, facts or "")
    return JsonResponse({"outcome": outcome}, status=status, headers={"Cache-Control": "no-store"})


def _body(request):
    """The signed raw body, or the answer that refuses it."""
    length = request.headers.get("Content-Length", "")
    if not length.isdigit() or int(length) > LIMIT:
        return None, _answer(413, "too_long")
    body = request.read(LIMIT + 1)
    if len(body) > LIMIT:
        return None, _answer(413, "too_long")
    wrong, fact = _signed(request, body)
    if wrong:
        return None, _answer(401, wrong, **({"seconds": fact} if wrong == "clock" else {}))
    return body, None


# record_intake has its own transaction. Around the whole view it would turn a database that is down into a 500.
@transaction.non_atomic_requests
@csrf_exempt  # no cookie and no browser: the signature is the proof
@require_POST
def lead(request):
    body, refused = _body(request)
    if refused:
        return refused
    try:
        values = _lead(body)
    except (ValueError, TypeError, RecursionError):
        return _answer(422, "invalid")
    place = dict(tenant_id=setting("CRM_INTAKE_TENANT_ID"), project_id=setting("CRM_INTAKE_PROJECT_ID"))
    for last in (False, True):
        try:
            _, outcome = record_intake(**place, **values)
            return _answer(201 if outcome == APPLIED else 200, "stored" if outcome == APPLIED else outcome, values["intake_key"])
        except CommandConflict:
            return _answer(409, "conflict", values["intake_key"])
        except ValueError:
            return _answer(422, "invalid", values["intake_key"])
        except IntegrityError:
            # The same lead twice at once: the second try finds the first one's row.
            if last:
                return _answer(503, "retry", values["intake_key"])
        except (DatabaseError, AccessUnavailable) as error:
            return _answer(503, "retry", values["intake_key"], error=type(error).__name__)


@transaction.non_atomic_requests
@csrf_exempt
@require_POST
def erase(request):
    body, refused = _body(request)
    if refused:
        return refused
    try:
        row = json.loads(body.decode("utf-8"), object_pairs_hook=_once)
        if not isinstance(row, dict) or set(row) != {"key"} or not isinstance(row["key"], str) or not LEAD_KEY.fullmatch(row["key"]):
            raise ValueError("the key alone")
    except (ValueError, TypeError, RecursionError):
        return _answer(422, "invalid")
    try:
        new = request_erasure(tenant_id=setting("CRM_INTAKE_TENANT_ID"), project_id=setting("CRM_INTAKE_PROJECT_ID"), intake_key=row["key"])
    except (DatabaseError, AccessUnavailable) as error:
        return _answer(503, "retry", row["key"], error=type(error).__name__)
    return _answer(202 if new else 200, "asked" if new else "replay", row["key"])


@require_GET
def health(request):
    with connection.cursor() as cursor:
        # Ready means that a lead would be stored now: this process is bound to the project, both are switched on, and a source exists.
        cursor.execute("SELECT crm_intake_ready(%s, %s)", [setting("CRM_INTAKE_TENANT_ID"), setting("CRM_INTAKE_PROJECT_ID")])
        return JsonResponse({"ok": cursor.fetchone()[0]})
