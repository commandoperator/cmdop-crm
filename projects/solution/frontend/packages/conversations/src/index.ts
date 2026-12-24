// @reforms-crm/conversations: how the CRM reads and answers a conversation, for every channel.
export { Thread } from './thread';
export type { ThreadProps } from './thread';
export { ReplyDock, SEND_GUARD_MS } from './reply-dock';
export type { ReplyDockProps } from './reply-dock';
export { Composer } from './composer';
export type { ComposerProps } from './composer';
export { emailChannel, messengerChannel, reviewKeyHint } from './channels';
export type { Channel } from './channels';
export { AttachmentList, ImagePreview } from './attachments';
export { CallCard } from './call-card';
export { DRAFT_TONES, attachmentKind, attachmentProblemWords, callStateWords, deliveryWords } from './model';
export type { AttachmentKind, AttachmentProblem, AttachmentStatus, CallState, Delivery, DraftSuggestion, DraftSuggestions, DraftTone, ReplyDockState, ReplyDraft, ThreadAttachment, ThreadCall, ThreadMessage } from './model';
export { docToPlain } from './plain';
export type { DocNode } from './plain';
export { PIN_THRESHOLD, distanceFromBottom, nextPinned } from './pin';
