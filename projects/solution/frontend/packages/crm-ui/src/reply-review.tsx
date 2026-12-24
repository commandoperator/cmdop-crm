'use client';

import { useId, type ReactNode } from 'react';
import { Button, Status } from '@djangocfg/ui-core';

// Structural copies of the Django communications serializers (SelectedReviewSerializer,
// SelectedConfirmationSerializer, SelectedReceiptSerializer). The generated `crm` client has no Review,
// confirmation or receipt operation yet; the host injects a client until they are registered.
export type ReviewedDraft = {
  revisionId: string;
  number: number;
  sender: string;
  to: readonly string[];
  cc: readonly string[];
  bcc: readonly string[];
  subject: string;
  body: string;
};

export type SelectedReview = { sourceId: string; ticketId: string; expiresAt: string; draft: ReviewedDraft };

export type SendIntentState = 'queued' | 'canceled' | 'claimed' | 'pending_provider' | 'held' | 'sent';

export type SelectedConfirmation = { sourceId: string; intentId: string; state: SendIntentState };

export type SelectedReceiptProvider =
  | { state: 'unobserved' }
  | { state: 'accepted' | 'unknown' | 'transmitted'; observedAt: string };

export type SelectedReceipt = {
  sourceId: string;
  intentId: string;
  state: SendIntentState;
  recordedAt: string;
  provider: SelectedReceiptProvider;
  conflict: boolean;
  /** Why the message might be answered; an older host does not say. */
  consent?: 'observed' | 'they_wrote' | 'none';
};

/** What the receipt lets the operator say, and nothing more. */
export type ReceiptOutcome = 'recorded' | 'not_sent' | 'unknown' | 'sent';

export function receiptOutcome(receipt: SelectedReceipt): ReceiptOutcome {
  if (receipt.state === 'sent' && receipt.provider.state === 'transmitted' && !receipt.conflict) return 'sent';
  if (receipt.conflict || receipt.provider.state === 'unknown') return 'unknown';
  if (receipt.state === 'canceled' || receipt.state === 'held') return 'not_sent';
  if (receipt.state === 'sent') return 'unknown';
  return 'recorded';
}

export type ReplyReviewState =
  | { state: 'loading' }
  | { state: 'ready'; review: SelectedReview; confirming?: boolean }
  /** The ticket's 60 seconds ran out, or confirmation answered 409. Nothing was sent. */
  | { state: 'expired' }
  /** Review answered 409: the saved revision changed or is no longer reviewable. */
  | { state: 'changed' }
  /** Confirmation answered 409: the review expired, the draft or assignment changed, another send is open, or sending
   * is closed. Nothing was sent. */
  | { state: 'not_confirmed' }
  /** 404: this deployment has no qualified review host, so Review is not mounted. */
  | { state: 'not_admitted' }
  /** 403: email access was withdrawn. No draft identity or text is kept. */
  | { state: 'denied' }
  | { state: 'signed_out' }
  /** Review could not be read; retrying reuses the same request ID. */
  | { state: 'unavailable' }
  /** Confirmation sent, but its answer was lost: the send may be recorded. It is never confirmed twice. */
  | { state: 'confirmation_unknown' }
  /** Confirmation recorded the send, but its receipt could not be read yet. */
  | { state: 'recorded'; intentId: string; checking?: boolean }
  | { state: 'receipt'; receipt: SelectedReceipt; recipient: string; subject: string; checking?: boolean };

export type ReplyReviewProps = {
  review: ReplyReviewState;
  /** Shown in the heading, e.g. "Project Alpha · Email". */
  scope: string;
  /** IANA time zone for times; the browser's when omitted. */
  timeZone?: string;
  onConfirm?: () => void;
  onBack?: () => void;
  onRetry?: () => void;
  onCheckAgain?: () => void;
  onNext?: () => void;
};

const list = (values: readonly string[]) => (values.length ? values.join(', ') : 'None');

function clock(value: string, timeZone?: string) {
  return new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit', timeZone }).format(new Date(value));
}

function Notice({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  const id = useId();
  return (
    <section className="crm-review crm-coverage" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {children}
      {action}
    </section>
  );
}

export function ReplyReview({ review, scope, timeZone, onConfirm, onBack, onRetry, onCheckAgain, onNext }: ReplyReviewProps) {
  const id = useId();
  const back = onBack && <Button type="button" variant="outline" onClick={onBack}>Back to the draft</Button>;
  switch (review.state) {
    case 'loading':
      return (
        <Notice title="Preparing the review">
          <Status role="status" className="crm-queue-status">The exact reply is being checked.</Status>
        </Notice>
      );
    case 'unavailable':
      return (
        <Notice title="Review unavailable" action={<>{onRetry && <Button type="button" onClick={onRetry}>Try again</Button>}{back}</>}>
          <p className="crm-meta">The review could not be read. Nothing was sent.</p>
        </Notice>
      );
    case 'expired':
      return (
        <Notice title="Review expired" action={back}>
          <p className="crm-meta">This review lasted 60 seconds. Nothing was sent; a fresh review checks the text again.</p>
        </Notice>
      );
    case 'changed':
      return (
        <Notice title="The draft changed" action={back}>
          <p className="crm-meta">This revision can no longer be reviewed. Nothing was sent; open the current draft.</p>
        </Notice>
      );
    case 'not_confirmed':
      return (
        <Notice title="Not sent" action={back}>
          <p className="crm-meta">This review can no longer be confirmed: it expired, the draft changed, another send is open, or sending is closed here. Nothing was sent.</p>
        </Notice>
      );
    case 'not_admitted':
      return (
        <Notice title="Review is not available yet" action={back}>
          <p className="crm-meta">Replies cannot be reviewed or sent from this workspace yet. The draft is kept.</p>
        </Notice>
      );
    case 'denied':
      return (
        <Notice title="Email access ended">
          <p className="crm-meta">Your access to this project's email was withdrawn. Nothing was sent.</p>
        </Notice>
      );
    case 'signed_out':
      return (
        <Notice title="Signed out">
          <p className="crm-meta">Sign in again to review this reply. Nothing was sent.</p>
        </Notice>
      );
    case 'confirmation_unknown':
      return (
        <Notice title="Not sure it was recorded">
          <p className="crm-meta">The confirmation's answer was lost. It may be recorded; it is not confirmed a second time. The desk shows the result.</p>
        </Notice>
      );
    case 'recorded':
      return (
        <Notice title="Reply recorded" action={onCheckAgain && (
          <Button type="button" onClick={onCheckAgain} disabled={review.checking} aria-busy={review.checking || undefined}>Check again</Button>
        )}>
          <p className="crm-meta">It is recorded to send, not yet sent. Its receipt could not be read; checking again reads it without sending.</p>
        </Notice>
      );
    case 'receipt':
      return <Receipt {...review} timeZone={timeZone} onBack={onBack} onCheckAgain={onCheckAgain} onNext={onNext} />;
    case 'ready': {
      const { draft, expiresAt } = review.review;
      return (
        <section className="crm-review" aria-labelledby={id}>
          <header className="crm-page-head">
            <h2 id={id}>Review reply</h2>
            <p className="crm-meta">{scope} · revision {draft.number}</p>
          </header>
          <h3>Exactly what will be sent</h3>
          <dl className="crm-review-fields">
            <dt>From</dt><dd>{draft.sender}</dd>
            <dt>To</dt><dd>{list(draft.to)}</dd>
            <dt>Cc</dt><dd>{list(draft.cc)}</dd>
            <dt>Bcc</dt><dd>{list(draft.bcc)}</dd>
            <dt>Subject</dt><dd>{draft.subject || '(no subject)'}</dd>
            <dt>Message</dt><dd className="crm-review-body">{draft.body}</dd>
          </dl>
          <p className="crm-meta">Valid until {clock(expiresAt, timeZone)}. Sending records one send of exactly this text.</p>
          <div className="crm-review-actions">
            <Button type="button" onClick={onConfirm} disabled={!onConfirm || review.confirming} aria-busy={review.confirming || undefined}>
              {review.confirming ? 'Recording…' : 'Send this reply'}
            </Button>
            {back}
          </div>
        </section>
      );
    }
  }
}

const receiptTitle: Record<ReceiptOutcome, string> = {
  recorded: 'Reply recorded', not_sent: 'Not sent', unknown: 'Send outcome unknown', sent: 'Sent',
};

function Receipt({ receipt, recipient, subject, checking, timeZone, onBack, onCheckAgain, onNext }:
  Extract<ReplyReviewState, { state: 'receipt' }> & Pick<ReplyReviewProps, 'timeZone' | 'onBack' | 'onCheckAgain' | 'onNext'>) {
  const id = useId();
  const outcome = receiptOutcome(receipt);
  const observed = receipt.provider.state === 'unobserved' ? null : clock(receipt.provider.observedAt, timeZone);
  return (
    <section className="crm-review" aria-labelledby={id} data-outcome={outcome}>
      <h2 id={id}>{receiptTitle[outcome]}</h2>
      <dl className="crm-review-fields">
        <dt>To</dt><dd>{recipient}</dd>
        <dt>Subject</dt><dd>{subject || '(no subject)'}</dd>
        <dt>Recorded</dt><dd>{clock(receipt.recordedAt, timeZone)}</dd>
        {outcome === 'recorded' && (
          <><dt>Sent</dt><dd>{receipt.provider.state === 'accepted' ? `Not yet: the email provider accepted it at ${observed}` : 'Not yet: waiting for the email provider'}</dd></>
        )}
        {outcome === 'not_sent' && (
          <><dt>Why</dt><dd>{receipt.state === 'canceled' ? 'Canceled before sending' : 'Held before sending'}</dd></>
        )}
        {outcome === 'unknown' && (
          <><dt>Provider</dt><dd>{receipt.conflict ? 'Reported conflicting results' : 'No answer observed yet'}</dd></>
        )}
        {outcome === 'sent' && (
          <><dt>Sent</dt><dd>{observed}</dd><dt>Delivery and read</dt><dd>Not observed by the CRM</dd></>
        )}
      </dl>
      {outcome === 'unknown' && <p className="crm-meta">Checking again looks up this same send. It never sends a second time.</p>}
      <div className="crm-review-actions">
        {outcome === 'unknown' && onCheckAgain && (
          <Button type="button" onClick={onCheckAgain} disabled={checking} aria-busy={checking || undefined}>Check again</Button>
        )}
        {outcome === 'not_sent' && onBack && <Button type="button" onClick={onBack}>Back to the draft</Button>}
        {(outcome === 'sent' || outcome === 'recorded') && onNext && <Button type="button" onClick={onNext}>{outcome === 'sent' ? 'Next item' : 'Back to the desk'}</Button>}
      </div>
    </section>
  );
}
