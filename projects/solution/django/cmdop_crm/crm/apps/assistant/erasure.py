"""A person who asks to be erased leaves the assistant's conversations too, before their 30 days end (cmdop_crm.crm.erasure).

A conversation goes whole when it was about one of their records or names them in its words. Its text is a model's, so nothing in it
can be blanked with certainty.
"""
import json
import re

from cmdop_crm.access.services import ALIAS

from .models import Approval, Command, Event, Proposal, Run, RunRead, Thread


def _about(tenant_id, records, people):
    runs = Run.objects.using(ALIAS).filter(tenant_id=tenant_id)
    known = {str(p) for p in people}
    for thread, kind, record, contacts in RunRead.objects.using(ALIAS).filter(run__tenant_id=tenant_id).values_list(
            "run__thread_id", "kind", "record_id", "contacts"):
        if record in records.get(kind, ()) or known.intersection(contacts):
            yield thread
    for kind, ids in records.items():
        yield from runs.filter(focus_kind=kind, focus_id__in=ids).values_list("thread_id", flat=True)
        yield from Proposal.objects.using(ALIAS).filter(run__tenant_id=tenant_id, target_kind=kind, target_id__in=ids).values_list(
            "run__thread_id", flat=True)


def _naming(tenant_id, words):
    # A name must stand as whole words, or "Ann" would take every "annual" with it.
    words = sorted({" ".join(w.split()) for w in words if len(w.strip()) > 2})
    if not words:
        return
    named = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), re.IGNORECASE)
    texts = {}
    for thread, title in Thread.objects.using(ALIAS).filter(tenant_id=tenant_id).values_list("pk", "title"):
        texts[thread] = [title]
    for thread, question in Run.objects.using(ALIAS).filter(tenant_id=tenant_id).order_by("created_at").values_list("thread_id", "question"):
        texts[thread].append(question)
    for thread, title, payload in Proposal.objects.using(ALIAS).filter(run__tenant_id=tenant_id).values_list("run__thread_id", "title", "payload"):
        texts[thread] += [title, json.dumps(payload, ensure_ascii=False)]
    for thread, title in Approval.objects.using(ALIAS).filter(run__tenant_id=tenant_id).values_list("run__thread_id", "title"):
        texts[thread].append(title)
    last = None
    for thread, run, kind, data in Event.objects.using(ALIAS).filter(run__tenant_id=tenant_id).order_by("run_id", "seq").values_list(
            "run__thread_id", "run_id", "kind", "data"):
        if kind in ("text", "text.delta"):
            if run == last:
                texts[thread][-1] += data["text"]  # an answer arrives in pieces that can cut a name in two
            else:
                texts[thread].append(data["text"])
            last = run
    for thread, parts in texts.items():
        if named.search(" ".join("\n".join(parts).split())):
            yield thread


def forget_person(*, tenant_id, records, people, words):
    """Remove every conversation of the organization about this person. The caller owns the transaction. Returns how many went."""
    threads = {*_about(tenant_id, records, people), *_naming(tenant_id, words)}
    found = list(Thread.objects.using(ALIAS).select_for_update().filter(pk__in=threads).values_list("pk", flat=True))
    for model in (Command, Proposal, RunRead, Event, Approval):
        model.objects.using(ALIAS).filter(run__thread__in=found).delete()
    Run.objects.using(ALIAS).filter(thread__in=found).delete()
    Thread.objects.using(ALIAS).filter(pk__in=found).delete()
    return len(found)
