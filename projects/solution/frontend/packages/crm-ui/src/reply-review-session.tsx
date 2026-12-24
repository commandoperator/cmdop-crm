'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  ReplyReview, type ReplyReviewProps, type ReplyReviewState, type SelectedConfirmation, type SelectedReceipt, type SelectedReview,
} from './reply-review';

export type ReplyReviewScope = { tenantId: string; projectId: string; sourceId: string };

/** The host's transport. Each call throws an error carrying `statusCode` for an HTTP answer, and anything else when the
 * answer was lost. Until the operations are registered, the host supplies fetch-based calls or a fixture. */
export type ReplyReviewClient = {
  present: (scope: ReplyReviewScope, body: { revisionId: string; requestId: string }) => Promise<SelectedReview>;
  confirm: (scope: ReplyReviewScope, body: { revisionId: string; ticketId: string }) => Promise<SelectedConfirmation>;
  receipt: (scope: ReplyReviewScope, intentId: string) => Promise<SelectedReceipt>;
};

export type ReplyReviewSessionProps = Omit<ReplyReviewProps, 'review' | 'onConfirm' | 'onRetry' | 'onCheckAgain'> & {
  scope: string;
  target: ReplyReviewScope;
  revisionId: string;
  client: ReplyReviewClient;
  /** For tests: the request ID and clock. */
  newRequestId?: () => string;
  now?: () => number;
};

function status(error: unknown): number | null {
  return typeof error === 'object' && error !== null && typeof (error as { statusCode?: unknown }).statusCode === 'number'
    ? (error as { statusCode: number }).statusCode : null;
}

function failed(error: unknown, conflict: 'changed' | 'not_confirmed'): ReplyReviewState {
  const code = status(error);
  if (code === 401) return { state: 'signed_out' };
  if (code === 403) return { state: 'denied' };
  if (code === 404) return { state: 'not_admitted' };
  if (code === 409) return { state: conflict };
  return { state: 'unavailable' };
}

export function ReplyReviewSession({ target, revisionId, client, newRequestId, now = Date.now, ...props }: ReplyReviewSessionProps) {
  // Depend on the selection's values, not on a target object the host may rebuild on every render.
  const { tenantId, projectId, sourceId } = target;
  const scope = useMemo<ReplyReviewScope>(() => ({ tenantId, projectId, sourceId }), [tenantId, projectId, sourceId]);
  const [review, setReview] = useState<ReplyReviewState>({ state: 'loading' });
  // One request ID per opened review: a retry after a lost answer gets the same ticket back.
  const requestId = useRef<string | null>(null);
  const confirmed = useRef(false);
  const live = useRef(true);
  useEffect(() => () => { live.current = false; }, []);
  const set = useCallback((next: ReplyReviewState) => { if (live.current) setReview(next); }, []);

  const present = useCallback(() => {
    requestId.current ??= (newRequestId ?? (() => crypto.randomUUID()))();
    set({ state: 'loading' });
    client.present(scope, { revisionId, requestId: requestId.current }).then(
      result => {
        if (result.draft.revisionId !== revisionId || result.sourceId !== scope.sourceId) return set({ state: 'changed' });
        set(now() >= Date.parse(result.expiresAt) ? { state: 'expired' } : { state: 'ready', review: result });
      },
      error => set(failed(error, 'changed')),
    );
  }, [client, scope, revisionId, newRequestId, now, set]);

  useEffect(() => { present(); }, [present]);

  // The ticket expires on the server after 60 seconds; the sheet stops offering it at the same moment.
  const expiresAt = review.state === 'ready' && !review.confirming ? Date.parse(review.review.expiresAt) : null;
  useEffect(() => {
    if (expiresAt === null) return;
    const timer = setTimeout(() => set({ state: 'expired' }), Math.max(0, expiresAt - now()));
    return () => clearTimeout(timer);
  }, [expiresAt, now, set]);

  const readReceipt = useCallback((intentId: string, recipient: string, subject: string) => {
    client.receipt(scope, intentId).then(
      receipt => set(receipt.intentId === intentId ? { state: 'receipt', receipt, recipient, subject } : { state: 'recorded', intentId }),
      error => {
        const code = status(error);
        if (code === 401) return set({ state: 'signed_out' });
        if (code === 403) return set({ state: 'denied' });
        // The send is recorded; only its evidence could not be read. Keep what is known, and never send again.
        if (live.current) setReview(current => current.state === 'receipt' ? { ...current, checking: false } : { state: 'recorded', intentId });
      },
    );
  }, [client, scope, set]);

  const draftFacts = useRef<{ recipient: string; subject: string } | null>(null);

  const confirm = useCallback(() => {
    if (review.state !== 'ready' || confirmed.current) return;
    confirmed.current = true;
    const { ticketId, draft } = review.review;
    draftFacts.current = { recipient: draft.to.join(', '), subject: draft.subject };
    set({ ...review, confirming: true });
    client.confirm(scope, { revisionId, ticketId }).then(
      result => {
        if (result.sourceId !== scope.sourceId) return set({ state: 'confirmation_unknown' });
        readReceipt(result.intentId, draftFacts.current!.recipient, draftFacts.current!.subject);
      },
      error => set(status(error) === null ? { state: 'confirmation_unknown' } : failed(error, 'not_confirmed')),
    );
  }, [review, client, scope, revisionId, readReceipt, set]);

  const checkAgain = useCallback(() => {
    if (review.state === 'receipt') {
      set({ ...review, checking: true });
      readReceipt(review.receipt.intentId, review.recipient, review.subject);
    } else if (review.state === 'recorded' && draftFacts.current) {
      set({ ...review, checking: true });
      readReceipt(review.intentId, draftFacts.current.recipient, draftFacts.current.subject);
    }
  }, [review, readReceipt, set]);

  return <ReplyReview {...props} review={review} onConfirm={confirm} onRetry={present} onCheckAgain={checkAgain} />;
}
