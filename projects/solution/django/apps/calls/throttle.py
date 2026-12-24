"""Fences on the public join, in the Django cache: a miss budget per address (a slug that names no open room) and a
join budget per room and address. Fixed windows, not sliding."""
from __future__ import annotations

from django.core.cache import cache


class RateLimited(Exception):
    pass


def _spent(key: str, limit: int) -> bool:
    return (cache.get(key) or 0) >= limit


def _spend(key: str, window: int) -> None:
    if not cache.add(key, 1, window):
        try:
            cache.incr(key)
        except ValueError:
            cache.add(key, 1, window)


def check_misses(address: str, *, limit: int) -> None:
    if _spent(f"crm:calls:miss:{address}", limit):
        raise RateLimited()


def record_miss(address: str, *, window: int) -> None:
    _spend(f"crm:calls:miss:{address}", window)


def spend_join(room_id, address: str, *, limit: int, window: int) -> None:
    key = f"crm:calls:join:{room_id}:{address}"
    if _spent(key, limit):
        raise RateLimited()
    _spend(key, window)
