import { useCallback, useEffect, useId, useRef, type RefObject } from 'react';
import { Button, ToolbarTitle } from '@djangocfg/ui-core/components';
import { ConversationStamp, type ConversationLink, LineButton } from './controls';
import { PhoneBack, V2Shell, useV2Labels, type V2PhoneView } from './shell';

// The morning brief as the Desk's start, one read of what the day starts with, in
// In working order. A section the person cannot read, or that has no source yet, says so and never shows a known zero.
// The component reads no clock: the host passes the day's words and every section as it read it.

export type BriefKey = 'new_leads' | 'replies' | 'follow_ups_today' | 'calls_today' | 'held' | 'gone_quiet' | 'waiting' | 'review';

export type BriefItem = Readonly<{
  id: string;
  /** A person or an opportunity, e.g. "Mia Wilson · Ocean Ridge villa". */
  title: string;
  /** One line of host text, e.g. what they wrote or the stage. */
  line?: string;
  /** Host time text, e.g. "06:58", "3 days", "11:00". */
  time?: string;
  stamp?: ConversationLink['stamp'];
  /** Short host note in the accent, e.g. "Draft ready". */
  note?: string;
}>;

export type BriefSection =
  | Readonly<{ key: BriefKey; state: 'ready'; items: readonly BriefItem[]; truncated?: boolean }>
  /** `reason`: host words, e.g. "No calendar is connected yet." */
  | Readonly<{ key: BriefKey; state: 'unavailable'; reason?: string }>;

export type MorningBriefState =
  | Readonly<{ state: 'ready'; day: string; sections: readonly BriefSection[] }>
  | Readonly<{ state: 'loading' | 'unavailable' | 'denied' }>;

export type BriefPosition = {
  expanded: boolean;
  scrollTop: number;
  outerTop: number;
  openQueues?: ('replies' | 'waiting')[];
  focus?: 'reload' | 'sections' | 'replies' | 'waiting';
};

export type MorningBriefProps = {
  /** In-memory only. The host must scope this to one viewer, session and project grant. */
  position?: RefObject<BriefPosition | null>;
  brief: MorningBriefState;
  /** Recheck the project's saved data. This never fetches a message body. */
  onReload?: () => void;
  /** Open one item where it lives (the conversation, the inquiry, the opportunity). */
  onOpen?: (section: BriefKey, id: string) => void;
  /** Some hosts can show a fact without an authorized destination. */
  canOpen?: (section: BriefKey, id: string) => boolean;
  /** Open the whole list behind a section; offered on a section the brief shows only in part. */
  onOpenSection?: (section: BriefKey) => void;
  /** On return, restore keyboard focus only if the source row is still readable. */
  returnTo?: { key: BriefKey; id?: string };
  onBack?: () => void;
  phoneView?: V2PhoneView;
};

const words: Record<Exclude<BriefKey, 'held'>, string> = {
  new_leads: 'New leads', replies: 'Replies owed', follow_ups_today: 'Follow-ups due today', calls_today: 'Calls today',
  gone_quiet: 'Gone quiet', waiting: 'Waiting on them', review: 'Monday review: open deals under 60%',
};

/** "Held for Casey" → "held for Casey": a heading's words inside a sentence, names kept. */
const inSentence = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);
const countText = (section: Extract<BriefSection, { state: 'ready' }>) => `${section.items.length}${section.truncated ? '+' : ''}`;

// The desktop list scrolls inside its pane. On a phone the window scrolls
// instead, and in short desktop windows both can have a nonzero offset.
function outerScroller(pane: HTMLElement) {
  for (let el = pane.parentElement; el; el = el.parentElement) {
    if (['auto', 'scroll'].includes(getComputedStyle(el).overflowY)) return el;
  }
  return document.scrollingElement;
}

export function MorningBrief({ brief, position, onReload, onOpen, canOpen, onOpenSection, returnTo, onBack, phoneView = 'list' }: MorningBriefProps) {
  const labels = useV2Labels();
  const details = useRef<HTMLDetailsElement>(null);
  const reload = useRef<HTMLButtonElement>(null);
  // The ready pane is detached during a read. Keep only its presentation,
  // never a subject, row or DOM node, and leave focus alone if the user moved.
  const restorePane = useCallback((pane: HTMLDivElement | null) => {
    if (!pane || !position) return;
    const outer = outerScroller(pane);
    const disclosure = details.current;
    const summary = disclosure?.querySelector('summary');
    const button = reload.current;
    const queues = (['replies', 'waiting'] as const).flatMap(key => {
      const queue = pane.querySelector<HTMLDetailsElement>(`details[data-brief-more="${key}"]`);
      return queue ? [{ key, queue }] : [];
    });
    const saved = position.current;
    if (saved) {
      position.current = null;
      if (disclosure) disclosure.open = saved.expanded;
      for (const { key, queue } of queues) queue.open = saved.openQueues?.includes(key) ?? false;
      pane.scrollTop = saved.scrollTop;
      if (outer) outer.scrollTop = saved.outerTop;
      if (document.activeElement === document.body) {
        if (saved.focus === 'reload') button?.focus({ preventScroll: true });
        if (saved.focus === 'sections') summary?.focus({ preventScroll: true });
        queues.find(({ key }) => key === saved.focus)?.queue.querySelector('summary')?.focus({ preventScroll: true });
      }
    }
    return () => {
      const active = document.activeElement;
      const focused = queues.find(({ queue }) => queue.querySelector('summary') === active)?.key;
      position.current = {
        openQueues: queues.filter(({ queue }) => queue.open).map(({ key }) => key),
        expanded: disclosure?.open ?? false,
        scrollTop: pane.scrollTop,
        outerTop: outer?.scrollTop ?? 0,
        focus: active === button ? 'reload' : active === summary ? 'sections' : focused,
      };
    };
  }, [position]);
  const title = (key: BriefKey) => (key === 'held' ? labels.queues.held : words[key]);
  const ready = brief.state === 'ready' ? brief.sections.filter((s): s is Extract<BriefSection, { state: 'ready' }> => s.state === 'ready') : [];
  const missing = brief.state === 'ready' ? brief.sections.filter(s => s.state === 'unavailable') : [];
  // On installations with only a few sources, keep the actionable rows above the fold.
  const compact = ready.length > 0 && missing.length >= ready.length;
  const singular: Partial<Record<BriefKey, string>> = {
    new_leads: 'new lead', replies: 'reply owed', follow_ups_today: 'follow-up due today', calls_today: 'call today',
  };
  // The line under the title: only what is there to do, from sections that were read.
  const summary = ready.filter((s) => s.items.length > 0 && s.key !== 'waiting')
    .map(s => {
      const one = s.items.length === 1 && !s.truncated ? singular[s.key] : undefined;
      return `${countText(s)} ${one ?? inSentence(title(s.key))}`;
    }).join(' · ');
  // Waiting is separate from work owed. Never call a populated waiting list empty.
  const waiting = ready.find(s => s.key === 'waiting' && s.items.length);
  const waitingLine = waiting && `${title('waiting')} · ${countText(waiting)} ${waiting.items.length === 1 && !waiting.truncated ? 'conversation' : 'conversations'}`;
  const partial = brief.state === 'ready' && brief.sections.some(s => s.state !== 'ready' || s.truncated);
  const empty = !ready.length ? 'No sections could be checked.'
    : partial ? 'No work found in the available sections.' : 'Nothing waits for you this morning.';
  return (
    <V2Shell layout="table" phoneView={phoneView}>
      <section className="v2-list v2-pane v2-table-pane" aria-label="Morning brief">
        <header className="v2-list-head v2-records-head">
          <PhoneBack onBack={onBack} label={labels.menu} />
          <ToolbarTitle title="Morning brief" subtitle={brief.state === 'ready' ? brief.day : undefined} />
        </header>
        {brief.state === 'ready' ? (
          <div ref={restorePane} className="v2-pane-scroll v2-brief">
            <div className="flex flex-wrap items-center justify-between gap-x-4">
              <div>
                <p className="v2-brief-summary" role="status">{summary || waitingLine || empty}</p>
                {onReload && <p className="v2-quiet v2-small">Based on saved CRM data. Recent mail may be missing.</p>}
              </div>
              {onReload && <Button ref={reload} type="button" variant="outline" className="min-h-11" onClick={onReload}>Reload brief</Button>}
            </div>
            <div className="v2-brief-grid">
              {(compact ? ready : brief.sections).map((section) => (
                <BriefCard key={section.key} section={section} title={title(section.key)} returnTo={returnTo?.key === section.key ? returnTo : undefined} onOpen={onOpen} canOpen={canOpen} onOpenSection={onOpenSection} />
              ))}
            </div>
            {compact && <details ref={details} className="v2-brief-missing">
              <summary>Unavailable sections ({missing.length})</summary>
              <ul>{missing.map(section => <li key={section.key}>
                <strong>{title(section.key)}</strong> · {section.reason ?? 'not connected or not shared with you'}
              </li>)}</ul>
            </details>}
          </div>
        ) : (
          <p className="v2-list-note" role="status">
            {{ loading: 'Reading the morning brief…', unavailable: 'The morning brief cannot be read right now. Nothing is lost; try again later.', denied: 'You do not have access to the Desk.' }[brief.state]}
          </p>
        )}
      </section>
    </V2Shell>
  );
}

function BriefCard({ section, title, onOpen, canOpen, onOpenSection, returnTo }: { section: BriefSection; title: string } & Pick<MorningBriefProps, 'onOpen' | 'canOpen' | 'onOpenSection' | 'returnTo'>) {
  const id = useId();
  const origin = useRef<HTMLButtonElement>(null);
  // The host consumes the Back target in its layout effect. Keep it for
  // this mount so a rerender before the phone pane appears cannot cancel focus.
  const target = useRef(returnTo).current;
  const more = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (!target || !origin.current) return;
    const frame = requestAnimationFrame(() => {
      if (document.activeElement !== document.body) return;
      // The queue can grow while a conversation is open.
      if (more.current?.contains(origin.current)) more.current.open = true;
      origin.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [target]);
  // Limit the preview, never the source count or the incomplete-data warning.
  const limit = 3;
  const remaining = section.state === 'ready' && (section.key === 'replies' || section.key === 'waiting')
    ? Math.max(0, section.items.length - limit) : 0;
  const renderItems = (items: readonly BriefItem[]) => (
    <ul className="v2-lines">
      {items.map((item) => (
        <li key={item.id}>
          <LineButton ref={target?.id === item.id ? origin : undefined} onClick={onOpen && (canOpen?.(section.key, item.id) ?? true) ? () => onOpen(section.key, item.id) : undefined}>
            <span className="v2-brief-item">
              <span className="v2-line-main">{item.title}</span>
              {item.line ? <span className="v2-quiet v2-brief-line">{item.line}</span> : null}
              {item.stamp && <ConversationStamp stamp={item.stamp} showLabel />}
            </span>
            {item.note ? <span className="v2-brief-note">{item.note}</span> : null}
            {item.time ? <time>{item.time}</time> : null}
          </LineButton>
        </li>
      ))}
    </ul>
  );
  return (
    <section className="v2-block v2-brief-card" aria-labelledby={id} data-state={section.state}>
      <h2 id={id} className="v2-brief-head">
        {title}
        {section.state === 'ready' ? <span className="v2-count">{countText(section)}</span> : null}
      </h2>
      {section.state === 'unavailable' ? (
        <p className="v2-quiet">Not available: {section.reason ?? 'not connected yet, or not shared with you.'}</p>
      ) : section.items.length === 0 ? (
        <p className="v2-quiet">None today.</p>
      ) : (
        <>
          {renderItems(remaining ? section.items.slice(0, limit) : section.items)}
          {remaining > 0 && (
            <details className="v2-brief-more" data-brief-more={section.key} ref={more}>
              <summary>{remaining} more {section.key === 'replies'
                ? remaining === 1 ? 'reply' : 'replies'
                : remaining === 1 ? 'conversation' : 'conversations'}</summary>
              {renderItems(section.items.slice(limit))}
            </details>
          )}
          {section.truncated && !onOpenSection && <p className="v2-quiet">Only part of this list could be checked.</p>}
          {section.truncated && onOpenSection ? (
            <Button ref={target && !target.id ? origin : undefined} variant="link" size="sm" className="h-auto justify-self-start px-0" onClick={() => onOpenSection(section.key)}>See all {inSentence(title)}</Button>
          ) : null}
        </>
      )}
    </section>
  );
}
