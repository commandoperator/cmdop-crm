"""Mandatory independent deployment admission for new mail effects.

The stage owner supplies a pinned configuration and a current read-only
record outside the database being restored. This module cannot create or
renew admission, establish recovery completeness, or authenticate a user.
Never mount a ready record into an unqualified recovery environment.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
import json
import os
from pathlib import Path
import re
import stat
from uuid import UUID

_SHA = re.compile(r"[0-9a-f]{64}")
_MAX_RECORD = 4096
# In production the Web confirms and the sender sends, each under its own database user: a record for each, one lock, one
# directory. A sandbox has a single process and `current.json`. No other name is a record.
ROLE_RECORDS = {"web": "web.json", "send": "send.json"}
_TWIN = {"web.json": "send.json", "send.json": "web.json"}


class EffectUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Mail effect admission unavailable.")


def _require(value):
    if not value:
        raise EffectUnavailable()


@dataclass(frozen=True, slots=True)
class EffectAdmission:
    """Trusted process-pinned identity; never derived from a browser or job."""
    installation: UUID
    generation: UUID
    stage: str
    database: str
    database_oid: int
    user: str
    host: str
    port: str
    recovery_sha256: str = field(repr=False)
    record_path: Path = field(repr=False)
    owner_uid: int = field(repr=False)
    lock_device: int = field(repr=False)
    lock_inode: int = field(repr=False)

    def __post_init__(self):
        _require(type(self.installation) is UUID and type(self.generation) is UUID
                 and self.installation.int != 0 and self.generation.int != 0)
        _require(self.stage in ("test", "integration", "release_candidate", "production"))
        _require(type(self.database_oid) is int and self.database_oid > 0)
        _require(all(type(v) is str and 0 < len(v) <= 253
                     and all(32 < ord(c) < 127 for c in v)
                     for v in (self.database,self.user,self.host,self.port)))
        _require(type(self.recovery_sha256) is str and _SHA.fullmatch(self.recovery_sha256))
        _require(isinstance(self.record_path,Path) and self.record_path.is_absolute()
                 and type(self.owner_uid) is int and self.owner_uid >= 0)
        _require(self.record_path.name in ("current.json", *_TWIN)
                 and type(self.lock_device) is int and self.lock_device >= 0
                 and type(self.lock_inode) is int and self.lock_inode > 0)

    def record(self):
        return {
            "schema": "crm.mail.effect-admission.v2",
            "installation": str(self.installation), "generation": str(self.generation),
            "stage": self.stage, "database": self.database, "database_oid": self.database_oid,
            "user": self.user, "host": self.host, "port": self.port,
            "recovery_sha256": self.recovery_sha256, "state": "ready",
            "lock_device": self.lock_device, "lock_inode": self.lock_inode,
        }


def _unique(pairs):
    out={}
    for key,value in pairs:
        _require(key not in out)
        out[key]=value
    return out


def _regular(info, owner_uid):
    return (stat.S_ISREG(info.st_mode) and info.st_uid == owner_uid
            and info.st_nlink == 1 and not info.st_mode & 0o022)


def _json_file(path, owner_uid):
    """Read bounded owner-controlled JSON, with no private values in errors."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            _require(_regular(info, owner_uid) and 0 < info.st_size <= _MAX_RECORD)
            raw = stream.read(_MAX_RECORD + 1)
            _require(0 < len(raw) <= _MAX_RECORD)
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        _require(type(data) is dict)
        return data, raw
    except (OSError, UnicodeError, ValueError, RecursionError):
        raise EffectUnavailable() from None


def _read(config, *, allow_held=False):
    data, raw = _json_file(config.record_path, config.owner_uid)
    expected = config.record()
    if allow_held and data.get("state") == "held":
        expected["state"] = "held"
    _require(data.keys() == expected.keys()
             and all(type(data[k]) is type(v) and data[k] == v for k,v in expected.items()))
    twin = _TWIN.get(config.record_path.name)
    if twin:
        # One side alone never opens: the same generation, state and lock on both, or both are closed.
        other, _ = _json_file(config.record_path.with_name(twin), config.owner_uid)
        _require(other.keys() == data.keys() and type(other["user"]) is str and other["user"] != data["user"]
                 and all(type(other[k]) is type(v) and other[k] == v for k,v in data.items() if k != "user"))
    return data, raw


def _lock_path(config):
    return config.record_path.with_name("dispatch.lock")


def _check_lock(config, info):
    _require(_regular(info, config.owner_uid)
             and (info.st_dev, info.st_ino) == (config.lock_device, config.lock_inode)
             and info.st_size == 0)


@contextmanager
def open_dispatch_lock(config):
    """Open the original pinned inode; never create, replace or unlink it.

    Local Linux filesystem, one trusted stage-owned directory mounted
    read-only into effect workers. Not a distributed lock or a security
    boundary against arbitrary privileged host code.
    """
    try:
        fd = os.open(_lock_path(config), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise EffectUnavailable() from None
    try:
        _check_lock(config, os.fstat(fd))
        yield fd
    finally:
        os.close(fd)


def check_dispatch_lock(config, fd=None):
    try:
        _check_lock(config, os.stat(_lock_path(config), follow_symlinks=False))
        if fd is not None:
            _check_lock(config, os.fstat(fd))
    except OSError:
        raise EffectUnavailable() from None


def _current_config():
    from django.conf import settings

    config = getattr(settings, "CRM_MAIL_EFFECT_ADMISSION", None)
    _require(type(config) is EffectAdmission)
    _require(os.environ.get("CRM_STAGE") == config.stage)
    return config


@contextmanager
def dispatch_lease():
    """Shared host lease across the entire trusted submit orchestration.

    The stage owner first closes admission, then obtains the exclusive
    lease to drain cooperating calls. An already-started external effect
    can remain unknown; releasing a lease never certifies no transmission.
    """
    config = _current_config()
    with open_dispatch_lock(config) as fd:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            raise EffectUnavailable() from None
        try:
            check_dispatch_lock(config, fd)
            require_effect_generation()
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)


def check_primary_target(config):
    """Exact primary identity check shared by effects and held recovery reads."""
    from django.db import DatabaseError, connections

    connection=connections["default"]
    target=connection.settings_dict
    _require(connection.vendor=="postgresql"
             and (target.get("NAME"),target.get("USER"),target.get("HOST"),str(target.get("PORT")))==(
                 config.database,config.user,config.host,config.port))
    try:
        with connection.cursor() as cursor:
            cursor.execute("""SELECT current_database(),current_user,current_schema(),
                (SELECT oid::bigint FROM pg_database WHERE datname=current_database())""")
            _require(cursor.fetchone()==(config.database,config.user,"public",config.database_oid))
    except DatabaseError:
        raise EffectUnavailable() from None


def require_effect_generation(expected=None):
    """Check exact current stage record and actual primary database identity.

    This is an operator-controlled deployment fence, not automatic restore
    detection. Database OIDs are not globally unique cluster identities.
    Same-target in-place restore requires closing admission and draining
    old workers *before* restore. The stage owner must independently verify
    recovery and provision a fresh generation before new work. Never infer
    that proof from a restored database or this record's digest alone.
    """
    config = _current_config()
    check_dispatch_lock(config)
    _read(config)
    check_primary_target(config)
    if expected is not None:
        _require(type(expected) is UUID and expected==config.generation)
    _read(config)
    check_dispatch_lock(config)
    return config.generation


def require_intent_generation(value):
    # NULL historical rows are not automatically renewed by a new process.
    _require(type(value) is UUID)
    return require_effect_generation(value)
