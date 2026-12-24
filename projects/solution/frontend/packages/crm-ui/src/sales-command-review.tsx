'use client';

import { useId, useLayoutEffect, useRef, useState } from 'react';
import { Button } from '@djangocfg/ui-core';

// This is a VIEW and a human-intent signal only, NOT an authority to write.
// The host must re-read the current session, actor/project grant, target
// revision and Django command receipt through the independently qualified
// The command fence boundary. A successful click is never represented as a saved record.

export type SalesReviewOperation =
  | 'crm_sales_lead_status'
  | 'crm_sales_lead_convert'
  | 'crm_sales_deal_stage'
  | 'crm_sales_deal_stage_undo'
  | 'crm_sales_deal_follow_up';

export type SalesReviewFacts = Readonly<{
  /** Distinct identity from the authenticated project and current actor. */
  projectId: string;
  projectName: string;
  actorId: string;
  actorName: string;
  recordId: string;
  recordName: string;
  /** The source revision read before opening the human review. */
  expectedVersion: number;
  operationId: SalesReviewOperation;
  operationName: string;
  before: string;
  after: string;
  /** A human-entered reason or observed source; never inferred authority. */
  evidence: string;
  /** True when the proposed transition enters a terminal stage. */
  finalStage: boolean;
}>;

export type SalesCommandReviewState =
  | { state: 'ready' | 'checking' | 'submitting'; facts: SalesReviewFacts; access: Readonly<{ read: boolean; change: boolean; final: boolean }> }
  | { state: 'verified'; newVersion: number }
  | { state: 'conflict' | 'denied' | 'signed_out' | 'unconfirmed' | 'not_admitted' | 'unavailable' };

export type SalesCommandReviewProps = {
  review: SalesCommandReviewState;
  /** Opening a fresh read produces a fresh review. Does not repeat a write. */
  onBack?: () => void;
  onRefresh?: () => void;
  /**
   * Human intent signal. The host MUST recheck actor/project/grants/version
   * and the exact operationId/commandId under command fence+native Django. Here
   * this is only injected by synthetic Storybook scenarios, never the Web.
   */
  onRequestSubmit?: () => void;
};

function Denial({ kind, onBack, onRefresh }: Pick<SalesCommandReviewProps, 'onBack' | 'onRefresh'> & {
  kind: Exclude<SalesCommandReviewState['state'], 'ready' | 'checking' | 'submitting' | 'verified'>;
}) {
  const title = {
    conflict: 'The record changed',
    denied: 'Sales access ended',
    signed_out: 'Sign in again',
    unconfirmed: 'Change not confirmed',
    not_admitted: 'Changes are not available here',
    unavailable: 'Review unavailable',
  }[kind];
  const message = {
    conflict: 'The current version must be checked again. This request will not be repeated.',
    denied: 'You no longer have permission to review this change.',
    signed_out: 'The previous account context cannot be reused.',
    unconfirmed: 'The change may already have been saved. Inspect the current record before starting anything new.',
    not_admitted: 'The private Sales command host has not been enabled for this project.',
    unavailable: 'The current record and permission checks could not be completed.',
  }[kind];
  return (
    <section className="crm-coverage crm-sales-block" aria-label={title}>
      <h1>{title}</h1>
      <p role="status" className="crm-sales-label">{message}</p>
      <div className="crm-sales-actions">
        {onBack && <Button type="button" variant="outline" onClick={onBack}>Back to the record</Button>}
        {onRefresh && (kind === 'conflict' || kind === 'unavailable') && (
          <Button type="button" onClick={onRefresh}>Read current record</Button>
        )}
      </div>
    </section>
  );
}

function attemptKey(facts: SalesReviewFacts) {
  // One local attempt per actor + project + record + PRE-WRITE revision, even
  // when an unknown result is followed by edited evidence, a different
  // destination or another operation. Never reset this latch until the host
  // has independently read a NEW server revision. Native Django remains the
  // real idempotency/permission authority; this is only a UI safety net.
  return JSON.stringify([
    facts.projectId, facts.actorId, facts.recordId, facts.expectedVersion,
  ]);
}

function consentScope(review: SalesCommandReviewState) {
  if (!('facts' in review)) return review.state;
  const { facts, access } = review;
  // Consent is for the exact displayed facts, and only this uninterrupted
  // ready/permission state. A new name, revoked grant or in-flight recheck
  // cannot silently reuse a checkbox from an earlier screen.
  return JSON.stringify([
    attemptKey(facts), facts.operationId, facts.before, facts.after,
    facts.evidence, facts.finalStage,
    facts.projectName, facts.actorName, facts.recordName, facts.operationName,
    access.read, access.change, access.final, review.state,
  ]);
}

export function SalesCommandReview({ review, onBack, onRefresh, onRequestSubmit }: SalesCommandReviewProps) {
  const id = useId();
  const [acknowledged, setAcknowledged] = useState<{ key: string; checked: boolean } | null>(null);
  const used = useRef(new Set<string>());
  const scope = consentScope(review);
  // Flush consent before paint on ANY source/scope/grant/status transition,
  // including ready -> denied/checking -> ready with identical record IDs.
  useLayoutEffect(() => setAcknowledged(null), [scope]);

  if (review.state === 'verified') {
    return (
      <section className="crm-coverage crm-sales-block" aria-label="Change verified">
        <h1>Change verified</h1>
        <p role="status" className="crm-sales-label">
          The current server record confirms version {review.newVersion}.
        </p>
        {onBack && <Button type="button" variant="outline" onClick={onBack}>Back to the record</Button>}
      </section>
    );
  }
  if (!('facts' in review)) {
    return <Denial kind={review.state} onBack={onBack} onRefresh={onRefresh} />;
  }

  const { facts, access } = review;
  const key = scope;
  const commandKey = attemptKey(facts);
  const canChange = access.read && access.change;
  const finalHeld = facts.finalStage;
  const canConfirm = review.state === 'ready' && canChange && !finalHeld &&
    Number.isSafeInteger(facts.expectedVersion) && facts.expectedVersion >= 1 &&
    Boolean(onRequestSubmit) && acknowledged?.key === key && acknowledged.checked && !used.current.has(commandKey);
  const alreadyAttempted = used.current.has(commandKey);
  const submit = () => {
    if (!canConfirm) return;
    used.current.add(commandKey); // latch BEFORE the host could attempt the only write
    setAcknowledged({ key, checked: false });
    onRequestSubmit?.(); // only a human signal: host revalidates everything
  };

  return (
    <section className="crm-sales-page crm-review-sheet-example" aria-labelledby={id}>
      <div className="crm-sales-stack crm-sales-sheet">
        <header className="crm-page-head crm-sales-head">
          <div>
            <h1 id={id}>Review Sales change</h1>
            <p className="crm-meta">{facts.projectName} · {facts.actorName}</p>
          </div>
        </header>
        <section className="crm-desk-block crm-sales-block" aria-label="Exact proposed change">
          <h2>{facts.operationName}</h2>
          <dl className="crm-desk-fields crm-sales-fields">
            <div><dt>Record</dt><dd>{facts.recordName}</dd></div>
            <div><dt>Current version</dt><dd>{facts.expectedVersion}</dd></div>
            <div><dt>From</dt><dd>{facts.before}</dd></div>
            <div><dt>To</dt><dd>{facts.after}</dd></div>
            <div><dt>Evidence</dt><dd>{facts.evidence || 'No evidence provided'}</dd></div>
          </dl>
        </section>
        {finalHeld ? (
          <section className="crm-coverage crm-sales-block" aria-label="Final stage held">
            <h2>Final stage held</h2>
            <p className="crm-meta">A final transition needs a separate human confirmation and current sales_final authority. This review cannot submit it.</p>
          </section>
        ) : !canChange ? (
          <section className="crm-coverage crm-sales-block" aria-label="Sales change permission missing">
            <h2>No change permission</h2>
            <p className="crm-meta">The current Sales grant does not permit this change. Nothing will be submitted.</p>
          </section>
        ) : !onRequestSubmit ? (
          <section className="crm-coverage crm-sales-block" aria-label="Review preview only">
            <h2>Review preview only</h2>
            <p role="status" className="crm-sales-label">
              The exact change is shown for inspection. Saving is not available in this environment.
            </p>
            <p className="crm-meta">No command has been sent. The server must recheck the account, project, permission and current version before enabling changes.</p>
          </section>
        ) : (
          <section className="crm-desk-block crm-sales-block" aria-label="Human approval">
            <label className="crm-sales-label">
              <input type="checkbox" checked={acknowledged?.key === key && acknowledged.checked}
                disabled={review.state !== 'ready' || alreadyAttempted}
                onChange={event => setAcknowledged({ key, checked: event.target.checked })} />
              {' '}I reviewed the project, current version and exact change
            </label>
            {review.state === 'checking' && (
              <p role="status" className="crm-sales-label">Checking current actor, grant and record…</p>
            )}
            {(review.state === 'submitting' || alreadyAttempted) && (
              <p role="status" className="crm-sales-label">Request already made. Verify the record; do not send it twice.</p>
            )}
            <p className="crm-meta">An approved click requests a fresh server check. It does not itself confirm a saved change.</p>
            <Button type="button" className="crm-desk-primary" disabled={!canConfirm} onClick={submit}>
              Request this change
            </Button>
          </section>
        )}
        {onBack && <Button type="button" variant="outline" onClick={onBack}>Back to the record</Button>}
      </div>
    </section>
  );
}
