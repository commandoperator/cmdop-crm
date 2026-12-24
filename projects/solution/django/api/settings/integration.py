"""Exact target boundary for the synthetic integration environment.

This is not production configuration. Never include credential values in errors.
"""

import re

DATABASE_URL = re.compile(
    r"postgresql://crm_synthetic:[A-Za-z0-9._~-]+@postgres:5432/crm_synthetic",
    re.ASCII,
)
REDIS_URL = "redis://redis:6379/0"
ORIGIN = "http://127.0.0.1:29561"


def validate_targets(database_url: str, redis_url: str, origin: str) -> None:
    if not isinstance(database_url, str) or not DATABASE_URL.fullmatch(database_url):
        raise RuntimeError("Synthetic integration requires its exact PostgreSQL target")
    if redis_url != REDIS_URL:
        raise RuntimeError("Synthetic integration requires its exact Redis target")
    if origin != ORIGIN:
        raise RuntimeError("Synthetic integration requires its exact loopback origin")


def validate_secret(secret_key: str) -> None:
    if not isinstance(secret_key, str) or len(secret_key) < 50 or not secret_key.strip():
        raise RuntimeError("Synthetic integration requires a valid private secret")
