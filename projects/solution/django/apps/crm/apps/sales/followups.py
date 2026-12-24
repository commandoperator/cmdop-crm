"""Follow-up rules as data. Pure: no database, no clock.

A stage's rule is a list of gaps in days (`follow_up_days`), one per follow-up done in that stage, then a repeating
gap (`follow_up_every`) or nothing. A pipeline's bands (`follow_up_bands`, `[[min_probability, max_gap], ...]`) set
the longest gap an open deal may go without contact; every three unanswered follow-ups drop the deal one band.
The nearer of the two wins. Neither means no rule: the date stays the operator's.
"""
import re
from datetime import timedelta

MAX_GAP = 3650
UNANSWERED_PER_BAND = 3


def validate_rule(days, every):
    if not isinstance(days, list) or len(days) > 24 or any(type(d) is not int or not 0 <= d <= MAX_GAP for d in days):
        raise ValueError("Invalid follow-up days.")
    if every is not None and (type(every) is not int or not 1 <= every <= MAX_GAP):
        raise ValueError("Invalid follow-up repeat.")


def validate_bands(bands):
    if not isinstance(bands, list) or len(bands) > 10:
        raise ValueError("Invalid follow-up bands.")
    floors = []
    for band in bands:
        if (not isinstance(band, list) or len(band) != 2 or any(type(x) is not int for x in band)
                or not 0 <= band[0] <= 100 or not 1 <= band[1] <= MAX_GAP):
            raise ValueError("Invalid follow-up band.")
        floors.append(band[0])
    if floors != sorted(floors, reverse=True) or len(set(floors)) != len(floors):
        raise ValueError("Bands go from the highest probability down.")


def stage_gap(days, every, step):
    if step < len(days):
        return days[step]
    return every


def band_gap(bands, probability, unanswered):
    if not bands or probability is None:
        return None
    index = next((i for i, (floor, _) in enumerate(bands) if probability >= floor), None)
    if index is None:
        return None
    index = min(index + unanswered // UNANSWERED_PER_BAND, len(bands) - 1)
    return bands[index][1]


def validate_dates(dates):
    """`[{"key": slug, "after": days since closing, "every": days or absent}, ...]`, at most five, each key once."""
    if not isinstance(dates, list) or len(dates) > 5:
        raise ValueError("Invalid follow-up dates.")
    keys = set()
    for item in dates:
        if (not isinstance(item, dict) or set(item) - {"key", "after", "every"} or type(item.get("key")) is not str
                or not re.fullmatch(r"[a-z0-9_]{1,32}", item["key"]) or item["key"] in keys
                or type(item.get("after")) is not int or not 1 <= item["after"] <= MAX_GAP
                or "every" in item and (type(item["every"]) is not int or not 1 <= item["every"] <= MAX_GAP)):
            raise ValueError("Invalid follow-up date.")
        keys.add(item["key"])


def next_date(*, closed_on, dates, since):
    """The first dated touch after `since`, as (day, key), or None. A repeating touch comes back every `every` days."""
    found = None
    for item in dates:
        day = closed_on + timedelta(days=item["after"])
        every = item.get("every")
        if day <= since and every:
            day += timedelta(days=((since - day).days // every + 1) * every)
        if day > since and (found is None or day < found[0]):
            found = (day, item["key"])
    return found


def next_follow_up(*, since, days, every, step, open_stage, bands=(), probability=None, unanswered=0, hold_until=None):
    """The next follow-up day after `since`, or None when no rule covers this stage."""
    gaps = [g for g in (stage_gap(days, every, step), band_gap(bands, probability, unanswered) if open_stage else None)
            if g is not None]
    if not gaps:
        return None
    due = since + timedelta(days=min(gaps))
    return hold_until if hold_until is not None and hold_until > due else due
