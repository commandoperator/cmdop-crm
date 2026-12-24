"""The production form of the effect admission: a pinned file for each role, read once at start.

Two things on purpose. The *pin* says which installation, database, role and lock this process belongs to; its SHA-256 stands
in the signed plan. The *record* in the stage owner's directory says whether effects are open now and is read again at every
effect. One file for both would let a changed file vouch for itself.

No pin: every confirmation and every send is closed, and all else runs. A pin that is not exactly right refuses to start.
Importable from settings before apps load.
"""
from hashlib import sha256 as digest
import json
import os
from pathlib import Path
import stat
from uuid import UUID

from .effect_admission import ROLE_RECORDS, EffectAdmission, EffectUnavailable, _unique

DIRECTORY = Path("/var/lib/crm-effect-admission")
_FIELDS = {"schema", "role", "installation", "generation", "stage", "database", "database_oid", "user", "host", "port",
           "recovery_sha256", "owner_uid", "lock_device", "lock_inode"}
_SCHEMA = "crm.mail.effect-pin.v1"


def effect_admission_from_file(path: Path, *, role: str, sha256: str, target: dict, directory: Path = DIRECTORY):
    """`target`: this process's own database settings (NAME, USER, HOST, PORT); `sha256`: the plan's digest of the file."""
    if role not in ROLE_RECORDS:
        raise ValueError("Unknown effect role.")
    if not path.exists():
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077 and info.st_size <= 4096):
                raise ValueError
            raw = handle.read(4097)
        if digest(raw).hexdigest() != sha256:
            raise ValueError
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if not (type(data) is dict and set(data) == _FIELDS and data["schema"] == _SCHEMA and data["role"] == role):
            raise ValueError
        if (data["database"], data["user"], data["host"], data["port"]) != tuple(str(target[k]) for k in ("NAME", "USER", "HOST", "PORT")):
            raise ValueError
        return EffectAdmission(
            installation=UUID(data["installation"]), generation=UUID(data["generation"]), stage=data["stage"],
            database=data["database"], database_oid=data["database_oid"], user=data["user"], host=data["host"], port=data["port"],
            recovery_sha256=data["recovery_sha256"], record_path=directory / ROLE_RECORDS[role], owner_uid=data["owner_uid"],
            lock_device=data["lock_device"], lock_inode=data["lock_inode"])
    except (OSError, UnicodeError, ValueError, TypeError, AttributeError, KeyError, RecursionError, EffectUnavailable):
        # Never which value: the log of a failed start is read by more people than the file.
        raise ValueError("Invalid effect admission pin.") from None
