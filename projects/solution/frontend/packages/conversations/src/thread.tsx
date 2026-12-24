import { useState, type ReactNode } from 'react';
import { Button } from '@djangocfg/ui-core/components';
import { ArrowDown } from 'lucide-react';
import { emailChannel, type Channel } from './channels';
import { AttachmentList } from './attachments';
import { CallCard } from './call-card';
import { deliveryWords, type AttachmentStatus, type ThreadMessage } from './model';
import { usePinnedScroll } from './use-pinned-scroll';
import './styles.css';

export type ThreadProps = {
  messages: readonly ThreadMessage[];
  channel?: Channel;
  /** Above the first message, inside the scroll: the subject, a status line, who it is with. */
  header?: ReactNode;
  /** Where an opened conversation sits: its newest message (a reply dock under it) or its top. */
  start?: 'start' | 'end';
  /** The other person's picture beside their messages; the host draws it (initials, a photo). */
  avatar?: (message: ThreadMessage) => ReactNode;
  /** Open one attachment; without it attachments are listed but not openable. */
  onOpenAttachment?: (messageId: string, attachmentId: string) => void;
  /** The host's state of each file it is opening, by attachment id (busy, or a problem in plain words). */
  attachmentStatus?: Readonly<Record<string, AttachmentStatus>>;
  /** Open the call a call row stands for; without it the row has no Open call. */
  onOpenCall?: (messageId: string) => void;
  /** Join a live call from its row. */
  onJoinCall?: (messageId: string) => void;
  /** Under the last message, inside the scroll (e.g. a Reply button when there is no dock). */
  footer?: ReactNode;
  /** The scroller's classes: the host's pane decides its size. */
  className?: string;
  /** The classes of the column inside the scroller (padding, reading width). */
  contentClassName?: string;
};

/** Threads longer than this show their older messages folded (header and one line), as Mail does. */
const OPEN_TAIL = 2;
const COLLAPSE_FROM = 4;

/**
 * A conversation read like a messenger: the other person on the left, ours on the right, the time always shown, quoted
 * history folded, our reply's delivery under it. The component is its own scroller and stays at the newest message
 * while the reader is there, also when the keyboard opens or the composer grows.
 */
export function Thread({ messages, channel = emailChannel, header, footer, start = 'start', avatar, onOpenAttachment, attachmentStatus, onOpenCall, onJoinCall, className, contentClassName }: ThreadProps) {
  const pin = usePinnedScroll(start, messages[0]?.id ?? 'empty');
  // Only mail folds its history: a messenger shows every message, as every messenger does.
  const collapsible = channel.layout === 'mail' && messages.filter((message) => !message.call).length >= COLLAPSE_FROM;
  // The folded set, not the open one: a message that arrives after the thread opened (our sent reply) is open.
  const [folded, setFolded] = useState<ReadonlySet<string>>(
    () => new Set(collapsible ? messages.filter((message) => !message.call).slice(0, -OPEN_TAIL).map((message) => message.id) : []),
  );
  const toggle = (id: string) => setFolded((now) => {
    const next = new Set(now);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const mail = channel.layout === 'mail';
  return (
    <div
      className={['cv-scroll', className].filter(Boolean).join(' ')}
      ref={pin.scroller}
      role="region"
      aria-label="Message history"
      tabIndex={0}
    >
      <div className={['cv-content', contentClassName].filter(Boolean).join(' ')} ref={pin.content}>
        {header}
        <ol className="cv-messages" data-layout={channel.layout}>
          {messages.map((message, index) => {
            const expanded = !folded.has(message.id);
            const day = message.day && message.day !== messages[index - 1]?.day ? message.day : null;
            if (message.call) {
              return (
                <li key={message.id} className="cv-message cv-event">
                  {day ? <p className="cv-day"><span>{day}</span></p> : null}
                  <CallCard call={message.call} time={message.time}
                    onOpen={onOpenCall && (() => onOpenCall(message.id))} onJoin={onJoinCall && (() => onJoinCall(message.id))} />
                </li>
              );
            }
            const head = (
              <>
                <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
                  {mail || !message.mine ? <strong className="font-semibold">{message.from}</strong> : null}
                  {mail && expanded && message.address ? <span className="text-xs font-normal text-muted-foreground">{message.address}</span> : null}
                  {mail && expanded && message.to ? <span className="basis-full text-xs font-normal text-muted-foreground">to {message.to}</span> : null}
                  {!expanded ? <span className="basis-full truncate text-sm font-normal text-muted-foreground">{message.preview ?? ''}</span> : null}
                </span>
                <time className="shrink-0 text-xs font-normal text-muted-foreground">{message.time}</time>
              </>
            );
            return (
              <li key={message.id} className="cv-message" data-mine={message.mine || undefined}>
                {day ? <p className="cv-day"><span>{day}</span></p> : null}
                {message.mine || !avatar ? null : <span className="cv-avatar">{avatar(message)}</span>}
                <div className="cv-bubble min-w-0">
                  {collapsible ? (
                    <Button
                      variant="ghost"
                      elevated={false}
                      aria-expanded={expanded}
                      onClick={() => toggle(message.id)}
                      className="h-auto w-full items-baseline justify-between gap-3 whitespace-normal px-0 py-0 text-left hover:bg-transparent"
                    >
                      {head}
                    </Button>
                  ) : (
                    <div className="flex items-baseline justify-between gap-3">{head}</div>
                  )}
                  {expanded ? (
                    <>
                      <div className="cv-body">{message.body}</div>
                      {message.quoted ? <Quoted text={message.quoted} /> : null}
                      {message.attachments && message.attachments.length > 0 ? (
                        <AttachmentList messageId={message.id} files={message.attachments} status={attachmentStatus} onOpen={onOpenAttachment} />
                      ) : null}
                    </>
                  ) : null}
                </div>
                {message.delivery ? (
                  <p className="cv-delivery" data-delivery={message.delivery} role="status">{deliveryWords[message.delivery]}{message.deliveryNote ? ` · ${message.deliveryNote}` : null}</p>
                ) : null}
              </li>
            );
          })}
        </ol>
        {footer}
      </div>
      {pin.pinned ? null : (
        <Button variant="outline" size="sm" className="cv-latest" onClick={pin.toBottom}>
          <ArrowDown aria-hidden />Latest
        </Button>
      )}
    </div>
  );
}

// In ink, underlined: the accent on a tinted bubble misses AA contrast at this size.
function Quoted({ text }: { text: string }) {
  const [shown, setShown] = useState(false);
  return (
    <div className="mt-2">
      <Button variant="link" className="h-auto px-0 text-xs text-foreground underline underline-offset-[3px]" aria-expanded={shown} onClick={() => setShown(!shown)}>
        {shown ? 'Hide quoted text' : 'Show quoted text'}
      </Button>
      {shown ? (
        <blockquote className="mt-2 whitespace-pre-line border-l-2 border-border pl-3 text-sm text-muted-foreground">{text}</blockquote>
      ) : null}
    </div>
  );
}
