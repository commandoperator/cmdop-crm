"""Bounded, read-only recovery comparison for the common CRM mail ledger.

An independently retained current checkpoint can reject an older restored
database, not establish completeness of external effects by itself. No
repair writes, ready issuer, restore, credential, queue or provider I/O.
The stage owner must freeze ALL writers, reconcile external high-water and
retain the approved checkpoint digest outside the restored database.
"""
from contextlib import contextmanager
from datetime import datetime
import fcntl
from hashlib import sha256
import json
import time
from uuid import UUID

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import DatabaseError, connections, router, transaction

from .effect_admission import (
    EffectUnavailable, _current_config, _read, _require, _unique, _SHA,
    check_dispatch_lock, check_primary_target, open_dispatch_lock,
)

SCHEMA = "crm.mail.recovery-checkpoint.v1"
MAX_ROWS = 20_000  # installation-wide across covered relations
MAX_BYTES = 32 * 1024 * 1024
MAX_ROW_BYTES = 128 * 1024
MAX_CHECKPOINT_BYTES = 32 * 1024
MAX_SECONDS = 20


def _encode(value):
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        _require(value.utcoffset() is not None)
        return value.isoformat()
    raise EffectUnavailable()


def _wire(value):
    try:
        return json.dumps(value, ensure_ascii=True, sort_keys=True,
                          separators=(",", ":"), allow_nan=False,
                          default=_encode).encode("ascii")
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise EffectUnavailable() from None


def _relations():
    # One explicit app-owned inventory. Include all concrete fields from
    # these common apps, including immutable draft payloads (hashed only).
    # Do NOT read native password hashes, tokens, profile or consumer data.
    out = {}
    for label in ("crm_access", "crm_communications"):
        config = apps.get_app_config(label)
        for model in config.get_models():
            _require(router.db_for_write(model) == "default")
            fields = tuple(sorted(f.attname for f in model._meta.concrete_fields))
            out[model._meta.label_lower] = (model, fields)
    user = get_user_model()
    _require(router.db_for_write(user) == "default")
    fields = tuple(sorted({user._meta.pk.attname, "is_active", "deleted_at",
                           "updated_at", "tokens_valid_after"}))
    _require(set(fields) <= {f.attname for f in user._meta.concrete_fields})
    out["native_account_stamps"] = (user, fields)
    return out


@contextmanager
def _held_snapshot():
    """Cooperative mail lease is exclusive; whole-stage freeze is external."""
    config = _current_config()
    connection = connections["default"]
    _require(connection.vendor == "postgresql" and connection.get_autocommit()
             and not connection.in_atomic_block)
    with open_dispatch_lock(config) as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            check_dispatch_lock(config, fd)
            record, raw = _read(config, allow_held=True)
            _require(record["state"] == "held")
            with transaction.atomic(using="default", durable=True):
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout = '3000ms'")
                check_primary_target(config)
                yield config, sha256(raw).hexdigest()
                # Do not return evidence if exact held record or lock changed.
                check_dispatch_lock(config, fd)
                _require(_read(config, allow_held=True)[1] == raw)
        except (OSError, DatabaseError):
            raise EffectUnavailable() from None
        # Closing the fd releases only this cooperative lock.


def _inventory():
    deadline = time.monotonic() + MAX_SECONDS
    rows = 0
    size = 0
    result = {}
    for label, (model, fields) in sorted(_relations().items()):
        digest = sha256(_wire({"fields": fields}) + b"\n")
        count = 0
        # Closed bounded iterator; don't accumulate draft bodies in a result.
        query = model._base_manager.using("default").order_by("pk").values_list(*fields)
        for row in query[:MAX_ROWS + 1].iterator(chunk_size=64):
            rows += 1
            value = _wire(row) + b"\n"
            size += len(value)
            _require(rows <= MAX_ROWS and size <= MAX_BYTES and len(value) <= MAX_ROW_BYTES
                     and time.monotonic() < deadline)
            digest.update(value)
            count += 1
        result[label] = {"fields": list(fields), "rows": count, "sha256": digest.hexdigest()}
        _require(time.monotonic() < deadline)
    return result


def capture_checkpoint() -> bytes:
    """Return private compact bytes for independent stage-owner retention.

    This can also read a stale database under a held pin. A fresh local
    capture is NEVER evidence that the selected history is authoritative.
    The operator must select and authenticate the actual independent
    high-water point, including external and current authorization facts.
    """
    try:
        with _held_snapshot() as (config, closed_sha):
            data = {
                "schema": SCHEMA,
                "installation": str(config.installation),
                "stage": config.stage,
                "generation": str(config.generation),
                "database": config.database,
                "database_oid": config.database_oid,
                "closed_sha256": closed_sha,
                "relations": _inventory(),
            }
            wire = _wire(data) + b"\n"
            _require(len(wire) <= MAX_CHECKPOINT_BYTES)
            return wire
    except (LookupError, DatabaseError, TypeError, ValueError, OSError):
        raise EffectUnavailable() from None


def _checkpoint(raw, expected_sha256):
    _require(type(raw) is bytes and 0 < len(raw) <= MAX_CHECKPOINT_BYTES
             and type(expected_sha256) is str and _SHA.fullmatch(expected_sha256)
             and sha256(raw).hexdigest() == expected_sha256)
    try:
        data = json.loads(raw.decode("ascii"), object_pairs_hook=_unique)
        _require(type(data) is dict and set(data) == {
            "schema", "installation", "stage", "generation", "database",
            "database_oid", "closed_sha256", "relations"})
        _require(data["schema"] == SCHEMA and _wire(data) + b"\n" == raw
                 and type(data["closed_sha256"]) is str and _SHA.fullmatch(data["closed_sha256"])
                 and type(data["database"]) is str and 0 < len(data["database"]) <= 253
                 and type(data["database_oid"]) is int and data["database_oid"] > 0)
        for key in ("installation", "generation"):
            value = UUID(data[key])
            _require(value.int != 0 and str(value) == data[key])
        relations = data["relations"]
        fields = _relations()
        _require(type(relations) is dict and relations.keys() == fields.keys())
        total = 0
        for label, row in relations.items():
            _require(type(row) is dict and set(row) == {"fields", "rows", "sha256"}
                     and row["fields"] == list(fields[label][1])
                     and type(row["rows"]) is int and 0 <= row["rows"] <= MAX_ROWS
                     and type(row["sha256"]) is str and _SHA.fullmatch(row["sha256"]))
            total += row["rows"]
        _require(total <= MAX_ROWS)
        return data
    except (UnicodeError, ValueError, TypeError, KeyError, AttributeError, RecursionError, LookupError):
        raise EffectUnavailable() from None


def compare_checkpoint(raw: bytes, *, expected_sha256: str) -> dict:
    """Compare against exact independently approved bytes, under held pin.

    This first implementation requires an isolated distinct database name
    and a new held generation of the same installation/stage. No reopening,
    no in-place restore, no per-row import, no permission/receipt mutation.
    """
    source = _checkpoint(raw, expected_sha256)
    try:
        with _held_snapshot() as (config, closed_sha):
            _require(source["installation"] == str(config.installation)
                     and source["stage"] == config.stage
                     and source["generation"] != str(config.generation)
                     and source["database"] != config.database)
            actual = _inventory()
            changed = [label for label in sorted(actual)
                       if actual[label] != source["relations"][label]]
            return {
                "schema": "crm.mail.recovery-comparison.v1",
                "checkpoint_sha256": expected_sha256,
                "target_generation": str(config.generation),
                "target_closed_sha256": closed_sha,
                "matching": not changed,
                "changed_relations": changed,
                "relations_checked": len(actual),
                "external_reconciled": False,
                "restore_authorized": False,
                "ready_authorized": False,
            }
    except (LookupError, DatabaseError, TypeError, ValueError, OSError):
        raise EffectUnavailable() from None
