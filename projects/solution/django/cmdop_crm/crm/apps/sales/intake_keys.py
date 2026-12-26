"""The lead intake's secrets and signature. No Django here: settings read the key file before the apps exist."""
from hashlib import sha256
import hmac
from pathlib import Path
import re

KEY_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")


def read_keys(path):
    return parse_keys(Path(path).read_text())


def parse_keys(text):
    """`id secret` per line, two lines while a secret changes. A malformed file stops the start."""
    found = {}
    for line in text.splitlines():
        if line.strip():
            key_id, _, secret = line.strip().partition(" ")
            if not KEY_ID.fullmatch(key_id) or not re.fullmatch(r"[0-9a-f]{64}", secret) or key_id in found:
                raise ValueError("The lead intake keys are malformed.")
            found[key_id] = bytes.fromhex(secret)
    if not 1 <= len(found) <= 2:
        raise ValueError("One or two lead intake keys are required.")
    return found


def sign(secret, key_id, at, method, path, body):
    return hmac.new(secret, f"v1\n{key_id}\n{at}\n{method}\n{path}\n".encode() + body, sha256).hexdigest()
