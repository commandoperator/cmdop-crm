"""Typed trusted setting for the review host; importable from settings before apps load."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import stat


@dataclass(frozen=True, slots=True)
class ReviewHostConfig:
    """Typed trusted setting `CRM_MAIL_REVIEW_HOST`; the routes are mounted only when it is present."""
    directory: Path = field(repr=False)
    owner_uid: int = field(repr=False)
    key_file: Path = field(repr=False)

    def __post_init__(self):
        if not (isinstance(self.directory, Path) and self.directory.is_absolute()
                and isinstance(self.key_file, Path) and self.key_file.is_absolute()
                and type(self.owner_uid) is int and self.owner_uid >= 0):
            raise ValueError("Invalid review host configuration.")


def review_host_from_file(path: Path, *, key_file: Path):
    """The production form of the setting: a protected JSON file `{"directory": "/abs", "owner_uid": N}`.

    Returns None when the file or the provider key is absent, so the routes stay unmounted (404). A file that exists but
    is not a regular, non-symlinked file owned by the running user and unreadable to others refuses to start.
    """
    if not (path.exists() and key_file.exists()):
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o077
                and info.st_size <= 4096):
            raise ValueError("Invalid review host configuration.")
        with os.fdopen(os.dup(fd), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    finally:
        os.close(fd)
    if not (type(data) is dict and set(data) == {"directory", "owner_uid"} and type(data["directory"]) is str
            and type(data["owner_uid"]) is int):
        raise ValueError("Invalid review host configuration.")
    return ReviewHostConfig(directory=Path(data["directory"]), owner_uid=data["owner_uid"], key_file=key_file)
