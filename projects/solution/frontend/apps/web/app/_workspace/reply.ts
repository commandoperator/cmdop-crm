/**
 * The answer to one conversation: open it, write, look at exactly what goes out, send, and say what became
 * of it. Django decides every step; this file only keeps what the person typed and which step the page is on.
 *
 * Nothing is sent before Send in the review. A lost answer to Send is never guessed: the same confirmation is asked again,
 * and Django answers it with the same intent.
 */
import { djangoFetch } from '@djangocfg/api';
import { useEffect, useRef, useState } from 'react';
import type { MailDeskProps, SelectedReview } from '@reforms-crm/ui';

import { refusalReason } from './kept-because.ts';
import { replyReviewClient } from './reply-review-client';
import { deliveryOf, sameLetter, type Delivery } from './reply-rules.ts';

type ReplyDockProps = NonNullable<MailDeskProps['reply']>;
type Saved = { source: string; revision: string | null; number: number; body: string };
type Step =
  | { at: 'rest'; opening?: boolean; note?: string }
  | { at: 'writing'; saving?: boolean; changed?: boolean; failed?: boolean }
  | { at: 'review'; shown: SelectedReview; sending?: boolean; unsure?: boolean }
  | { at: 'sent'; intent: string; body: string; delivery: Delivery; theyWrote?: boolean };
/** `tried`: the last text given to Django, also when its answer was lost. */
type Talk = { step: Step; body: string; editor?: string; saved?: Saved; tried?: { id: string; number: number; body: string } };

const REST: Talk = { step: { at: 'rest' }, body: '' };
const code = (error: unknown) => (error instanceof Error && 'statusCode' in error ? error.statusCode : null);

export type ReplyOnPage = Readonly<{
  /** The dock under the conversation; undefined once an answer is on its way. */
  dock?: ReplyDockProps;
  /** Our own letter, until the mailbox shows it. */
  letter?: Readonly<{ body: string; delivery: Delivery; note?: string }>;
}>;

export function useReply({ tenantId, projectId, sourceId, mayReply, name, email, onDenied, onSent }: {
  tenantId: string; projectId: string; sourceId: string | null; mayReply: boolean; name: string; email: string;
  onDenied: (what: 'project' | 'thread') => void; onSent: () => void;
}): ReplyOnPage {
  // What was typed stays with its conversation while the page is open; each step of another one cannot touch it.
  const [talks, setTalks] = useState<Readonly<Record<string, Talk>>>({});
  const talk = (sourceId && talks[sourceId]) || REST;
  const latest = useRef(talks);
  latest.current = talks;
  const change = (id: string, next: Partial<Talk> | ((now: Talk) => Partial<Talk>)) => setTalks(all => {
    const now = all[id] ?? REST;
    return { ...all, [id]: { ...now, ...(typeof next === 'function' ? next(now) : next) } };
  });
  const project = `/apix/crm/tenants/${tenantId}/projects/${projectId}`;
  const post = <T,>(path: string, body: object) => djangoFetch<T>(project + path, {
    method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, cache: 'no-store', expectedStatus: 200,
  });
  const at = (source: string) => ({ tenantId, projectId, sourceId: source });

  /** True when the error took the page away. */
  function denied(error: unknown) {
    const status = code(error);
    if (status === 401) onDenied('project');
    else if (status === 403) onDenied('thread');
    return status === 401 || status === 403;
  }

  async function open(id: string) {
    change(id, { step: { at: 'rest', opening: true } });
    try {
      const { replySourceId: source } = await post<{ replySourceId: string }>(`/workspace/inbox/threads/${id}/reply/`, {});
      const kept = await djangoFetch<{ state: string; draft?: { revisionId: string; number: number; body: string } }>(
        `${project}/inquiries/${source}/draft/`, { method: 'GET', headers: { Accept: 'application/json' }, cache: 'no-store', expectedStatus: 200 });
      const draft = kept.state === 'ready' ? kept.draft : undefined;
      const saved: Saved = { source, revision: draft?.revisionId ?? null, number: draft?.number ?? 0, body: draft?.body ?? '' };
      // Words typed here win over an empty draft, an unchanged one, and one this page saved without hearing of it. A draft that somebody saved meanwhile is what "Reload" asks for.
      change(id, now => {
        const elsewhere = draft && (now.saved?.source !== source || now.saved.number !== draft.number);
        const mine = draft && now.tried?.body === draft.body;
        const keep = now.body.trim() && !(elsewhere && now.saved && !mine);
        return { saved, step: { at: 'writing' }, ...(keep ? {} : { body: saved.body, editor: undefined }) };
      });
    } catch (error) {
      if (denied(error)) return;
      const detail = refusalReason(error) && error instanceof Error ? error.message : null;
      change(id, { step: { at: 'rest', note: detail ?? 'The reply could not be opened. Nothing was sent.' } });
    }
  }

  async function review(id: string) {
    const now = latest.current[id];
    if (!now?.saved || !now.body.trim() || now.step.at === 'sent') return;
    change(id, { step: { at: 'writing', saving: true } });
    try {
      let saved = now.saved;
      if (saved.body !== now.body || !saved.revision) {
        // The same text at the same number is the same command: a repeat after a lost answer adds no second version.
        const tried = now.tried?.body === now.body && now.tried.number === saved.number ? now.tried : { id: crypto.randomUUID(), number: saved.number, body: now.body };
        change(id, { tried });
        const { draft } = await post<{ draft: { revisionId: string; number: number } }>(`/inquiries/${saved.source}/draft/revisions/`,
          { operationId: tried.id, expectedNumber: tried.number, body: tried.body });
        saved = { ...saved, revision: draft.revisionId, number: draft.number, body: now.body };
        change(id, { saved });
      }
      const shown = await replyReviewClient.present(at(saved.source), { revisionId: saved.revision!, requestId: crypto.randomUUID() });
      change(id, { step: { at: 'review', shown } });
    } catch (error) {
      if (denied(error)) return;
      change(id, { step: code(error) === 409 ? { at: 'writing', changed: true } : { at: 'writing', failed: true } });
    }
  }

  async function send(id: string) {
    const now = latest.current[id];
    if (now?.step.at !== 'review' || !now.saved || now.step.sending) return;
    let { shown } = now.step;
    const { unsure } = now.step;
    const target = at(now.saved.source);
    change(id, { step: { at: 'review', shown, sending: true, unsure } });
    try {
      // The check lasts a minute. A new one may go out at once only when it shows the very letter the person just read.
      if (!unsure && Date.parse(shown.expiresAt) - Date.now() < 5000) {
        const again = await replyReviewClient.present(target, { revisionId: shown.draft.revisionId, requestId: crypto.randomUUID() });
        const same = sameLetter(again.draft, shown.draft);
        shown = again;
        if (!same) return change(id, { step: { at: 'review', shown } });
      }
    } catch (error) {
      if (denied(error)) return;
      return change(id, { step: code(error) === 409 ? { at: 'writing', changed: true } : { at: 'review', shown } });
    }
    try {
      const { intentId, state } = await replyReviewClient.confirm(target, { revisionId: shown.draft.revisionId, ticketId: shown.ticketId });
      change(id, { step: { at: 'sent', intent: intentId, body: shown.draft.body, delivery: deliveryOf(state) }, body: '', editor: undefined });
    } catch (error) {
      if (denied(error)) return;
      // 409: this check confirms nothing now; "Reload" then says whether an answer is on its way. Anything else is unknown: Send asks with the same ticket.
      change(id, { step: code(error) === 409 ? { at: 'writing', changed: true } : { at: 'review', shown, unsure: true } });
    }
  }

  // What became of it: asked while the page is open, until it is sent or given up.
  const step = talk.step;
  const waiting = step.at === 'sent' && step.delivery === 'sending' ? step.intent : null;
  const source = talk.saved?.source;
  const sent = useRef(onSent);
  sent.current = onSent;
  useEffect(() => {
    if (!waiting || !sourceId || !source) return;
    let left = 60;
    const timer = setInterval(() => {
      if (left-- <= 0) {
        clearInterval(timer);
        change(sourceId, now => now.step.at === 'sent' ? { step: { ...now.step, delivery: 'unconfirmed' } } : {});
        return;
      }
      replyReviewClient.receipt(at(source), waiting).then(receipt => {
        const delivery = deliveryOf(receipt.state);
        if (delivery === 'sending') return;
        change(sourceId, now => now.step.at === 'sent' && now.step.intent === waiting ? { step: { ...now.step, delivery, theyWrote: receipt.consent === 'they_wrote' } } : {});
        if (delivery === 'sent') sent.current();
      }).catch(() => undefined);
    }, 5000);
    return () => clearInterval(timer);
  }, [waiting, sourceId, source, tenantId, projectId]);

  if (!sourceId || !mayReply) return { dock: { state: { state: 'off' } } };
  if (step.at === 'sent') return { letter: { body: step.body, delivery: step.delivery, note: step.theyWrote ? 'Answered because they wrote to you' : undefined },
    // Known not to have gone, or not known to the end: opening asks Django, which says whether an answer is still on its way.
    ...(step.delivery === 'failed' || step.delivery === 'unconfirmed' ? { dock: { state: { state: 'rest', to: name || email }, onOpen: () => void open(sourceId) } } : {}) };
  const to = name && name !== email ? `${name} <${email}>` : email;
  if (step.at === 'rest') return { dock: step.note
    ? { state: { state: 'off', reason: step.note }, onOpen: () => void open(sourceId) }
    : { state: { state: 'rest', to: name || email, opening: step.opening }, onOpen: step.opening ? undefined : () => void open(sourceId) } };
  if (step.at === 'review') return { dock: {
    state: { state: 'review', version: step.shown.draft.number, sending: step.sending, unsure: step.unsure && !step.sending,
      draft: { from: step.shown.draft.sender, to: step.shown.draft.to.join(', '), subject: step.shown.draft.subject, body: step.shown.draft.body } },
    onEdit: step.unsure ? undefined : () => change(sourceId, { step: { at: 'writing' } }),
    onSend: () => void send(sourceId),
  } };
  return { dock: {
    state: { state: 'writing', draft: { from: '', to, body: talk.body, source: talk.editor }, version: talk.saved?.number || undefined, failed: step.failed,
      saved: step.saving ? 'saving' : step.changed ? 'changed' : talk.saved?.number && talk.saved.body === talk.body ? 'saved' : undefined },
    onChange: (body, editor) => change(sourceId, now => now.step.at === 'writing' && !now.step.saving
      ? { body, editor, step: now.step.changed ? now.step : { at: 'writing' } } : {}),
    onFold: () => change(sourceId, { step: { at: 'rest' } }),
    onReview: () => void review(sourceId),
    onReload: () => void open(sourceId),
  } };
}
