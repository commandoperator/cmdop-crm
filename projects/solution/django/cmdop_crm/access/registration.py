"""Who may open an account in a deployment whose registration is closed: the people its operator named.

`CRM_INVITED_SHA256` lists the SHA-256 of their addresses (trimmed, lower case), the same form as the owners named to
provisioning, so no address stands in a plan or a log. Nobody named means that only existing accounts sign in.
"""
import hashlib
import os
import re


def invited_hashes(value):
    hashes = frozenset(h for h in value.split(",") if h)
    if any(not re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes):
        raise ValueError("CRM_INVITED_SHA256 lists SHA-256 values")
    return hashes


def is_invited(email, site_key=None):
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()
    return digest in invited_hashes(os.environ.get("CRM_INVITED_SHA256", ""))
