import type { ReactNode } from 'react';

/** Our reply's true state: never "sent" before the provider's Sent copy is found. */
export type Delivery = 'sending' | 'sent' | 'unconfirmed' | 'failed';

export const deliveryWords: Readonly<Record<Delivery, string>> = {
  sending: 'Sending…', sent: 'Sent', unconfirmed: 'Not confirmed yet', failed: 'Not sent',
};

/** A call's state as its card says it: unopened = the link was sent and nobody joined; ended = over, and nothing was recorded. */
export type CallState = 'live' | 'working' | 'held' | 'ready' | 'failed' | 'unopened' | 'ended';

export const callStateWords: Readonly<Record<CallState, string>> = {
  live: 'Live', working: 'Summary on the way', held: 'Summary on hold', ready: 'Ready', failed: 'Not processed', unopened: 'Link not opened', ended: 'Ended',
};

/** A call in the conversation: a centred row, not a bubble. The host words every text; the package reads no clock. */
export type ThreadCall = Readonly<{
  /** "Video call · 14 min". */
  title: string;
  state: CallState;
  /** The summary's first sentence, one line. */
  summary?: string;
}>;

export type ThreadAttachment = Readonly<{
  id: string;
  name: string;
  /** Host text ("412 KB"). */
  size: string;
  /** The type the server found in the bytes, not the one the sender claimed. */
  type?: string;
  /** The server lets this file show in place (png, jpeg, gif, webp only). */
  inline?: boolean;
}>;

/** What a click does: an image opens in place, a PDF in a new tab, anything else downloads (no viewer runs a file). */
export type AttachmentKind = 'image' | 'pdf' | 'file';
export function attachmentKind(file: Pick<ThreadAttachment, 'type' | 'inline'>): AttachmentKind {
  // `image/*`: the listing knows only that the sender called it an image; the server sniffs the bytes when it opens.
  if (file.inline && /^image\/(png|jpeg|gif|webp|\*)$/.test(file.type ?? '')) return 'image';
  if (file.type === 'application/pdf') return 'pdf';
  return 'file';
}

/** Why a file did not open, as the gateway says it (U5). */
export type AttachmentProblem = 'busy' | 'too-large' | 'gone' | 'denied';
export const attachmentProblemWords: Readonly<Record<AttachmentProblem, string>> = {
  busy: 'the mailbox is busy. Try again in a minute.',
  'too-large': 'too large to open here. Open it in the mailbox.',
  gone: 'no longer in the mailbox.',
  denied: 'you cannot open files in this conversation.',
};
export type AttachmentStatus = Readonly<{ state: 'busy' }> | Readonly<{ state: 'problem'; problem: AttachmentProblem }>;

export type ThreadMessage = Readonly<{
  id: string;
  /** "You" for the owner's own message. */
  from: string;
  mine: boolean;
  /** Host text ("10:24", "Mon 14:02"); the package reads no clock. */
  time: string;
  /** Sender address, shown under the name (e-mail). */
  address?: string;
  /** Recipients as the host words them, e.g. "You" or "You, Sofia Lane" (e-mail). */
  to?: string;
  body: ReactNode;
  /** One line shown while the message is folded in a long thread. */
  preview?: string;
  /** Earlier text the sender quoted; hidden until "Show quoted text". */
  quoted?: string;
  /** Names and sizes only; the host decides whether an attachment can be opened. */
  attachments?: readonly ThreadAttachment[];
  /** Host day heading ("Today", "Mon 14 Dec"); a divider shows where it changes. */
  day?: string;
  delivery?: Delivery;
  /** One more fact about our letter, beside its state. */
  deliveryNote?: string;
  /** This message is a call: drawn as a call row; `body` is not shown. */
  call?: ThreadCall;
}>;

export type ReplyDraft = Readonly<{
  /** The sender as the other person will see it, e.g. "Reforms <office@example.com>". */
  from: string;
  /** Recipients as sent, e.g. "Anna Keller <anna.keller@example.com>". */
  to: string;
  /** E-mail only; a channel without subjects leaves it out. */
  subject?: string;
  /** Exactly what is sent (phase A: plain text, see `docToPlain`). */
  body: string;
  /** The editor's own text (Markdown from TipTap), so a reopened draft looks as it was written. */
  source?: string;
}>;

/** Short, Standard and Warm. */
export type DraftTone = 'short' | 'standard' | 'warm';
export const DRAFT_TONES: readonly DraftTone[] = ['short', 'standard', 'warm'];

/** One prepared draft. `withheld`: it named money terms, so the owner writes that part; `missing`: how many
 * `[MISSING: …]` marks it carries, facts the material did not give. */
export type DraftSuggestion = Readonly<{ body: string; withheld?: boolean; missing?: number }>;

/** The drafts the engine prepared for this reply; the host fetches them, the dock only shows them. */
export type DraftSuggestions = Readonly<{
  tones: Readonly<Record<DraftTone, DraftSuggestion>>;
  /** The tone now in the composer, when the draft started from one. */
  tone?: DraftTone;
  /** The Standard draft also waits in the mailbox's Drafts folder (send it from Apple Mail too). */
  inMailbox?: boolean;
  /** Claude is rewriting the draft by the person's words. */
  revising?: boolean;
  /** The last rewrite could not be done; the draft is unchanged. */
  reviseFailed?: boolean;
}>;

export type ReplyDockState =
  /** One quiet line inviting a reply; `ready`: a prepared draft waits behind it. */
  | { state: 'rest'; to: string; ready?: boolean; /** The host is asking whether this message may be answered. */ opening?: boolean }
  /** The open composer. `saved`: the host's autosave of the server revision. */
  | { state: 'writing'; draft: ReplyDraft; saved?: 'saving' | 'saved' | 'changed'; version?: number; suggestions?: DraftSuggestions; /** The last check failed without an answer; what was typed is kept. */ failed?: boolean }
  /** The exact message that Send will send. */
  | { state: 'review'; draft: ReplyDraft; version: number; sending?: boolean; /** Send got no answer: pressing it again repeats the same confirmation, never a second letter. */ unsure?: boolean }
  /** No composer, one line that says why: sending is switched off, or this message cannot be answered. */
  | { state: 'off'; reason?: string };
