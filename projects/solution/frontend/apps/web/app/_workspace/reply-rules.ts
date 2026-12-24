// Pure rules of an answer.
import type { MailMessage, SendIntentState } from '@reforms-crm/ui';

export type Delivery = NonNullable<MailMessage['delivery']>;

/** What the page may say about a confirmed answer. "Sent" only once the copy was found in the mailbox. */
export function deliveryOf(state: SendIntentState): Delivery {
  return state === 'sent' ? 'sent' : state === 'canceled' ? 'failed' : state === 'held' ? 'unconfirmed' : 'sending';
}

type Letter = { revisionId: string; sender: string; to: readonly string[]; cc: readonly string[]; bcc: readonly string[]; subject: string; body: string };
/** Whether a second check shows exactly the letter the person has read. */
export function sameLetter(a: Letter, b: Letter): boolean {
  const facts = (l: Letter) => JSON.stringify([l.revisionId, l.sender, l.to, l.cc, l.bcc, l.subject, l.body]);
  return facts(a) === facts(b);
}
