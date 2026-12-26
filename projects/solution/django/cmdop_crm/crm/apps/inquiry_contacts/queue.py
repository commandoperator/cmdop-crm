"""Which queue a stored conversation is in. Pure: facts of one summary in, a word out.

- `waiting`: the newest message is ours. `reply`: somebody else wrote last.
- `done`: a person said so, about the messages up to a moment. A newer message brings the conversation back by itself.
- `snoozed`: put off until a day. On that day, or with a newer message, it is in its queue again.
- `archived`: the owner archived or deleted it in the mailbox itself; the poller saw it leave the Inbox.
- `muted`: a person muted this sender in this project (MutedSender). Only All mail shows it, until they are unmuted; also somebody in People.
- `automatic`: nobody waits for an answer: a no-reply address, or a one-time code. Only All mail shows it. Somebody in People is never automatic.

A wrong hit hides a client without a sound, a miss costs one click on Done. So the rule is short: fixed words of a sign-in mail, and addresses
that nobody answers from. A robot that passes on inquiries (`robot@`, `info@`), and `marketing@`, `news@`, `updates@`, `promo@`, where people
write first, stay in Needs reply. The page says how many automatic messages there are.
"""
import re

STATES = ("reply", "waiting", "done", "automatic", "archived", "muted", "snoozed")
SENDER = re.compile(
    r"^(?:no-?reply|do-?not-?reply|noanswer|mailer-daemon|postmaster|bounces?|notifications?|notify|alerts?|newsletters?|digest)(?:[-+=].*)?$")
CODE = re.compile(r"\b(?:sign-?in|log-?in|verification|confirmation|one-time) code\b", re.IGNORECASE)


def automatic(sender_email, subject):
    local = (sender_email or "").strip().lower().rpartition("@")[0]
    return bool(SENDER.match(re.sub(r"[._]", "-", local)) or CODE.search(subject or ""))


def queue_of(*, ours, known, sender_email, subject, latest_at, done_until, in_inbox, muted=False, wake_on=None, today=None):
    if done_until is not None and latest_at <= done_until and (wake_on is None or today < wake_on):
        return "done" if wake_on is None else "snoozed"
    if not in_inbox:
        return "archived"
    if ours:
        return "waiting"
    if muted:
        return "muted"
    return "automatic" if not known and automatic(sender_email, subject) else "reply"
