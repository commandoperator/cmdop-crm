import { useEffect, useRef, useState, type ReactNode, type Ref } from 'react';
import { Button, InputGroup, InputGroupAddon, InputGroupInput, Item, SegmentedControl } from '@djangocfg/ui-core/components';
import { Search } from 'lucide-react';

// Shared V2 controls, each a thin arrangement of ui-core components. The look comes from the theme
// preset; the classes here are layout only.

/** One selectable row of a V2 list (a conversation, a person, a deal, a lead). */
export function RowButton({ selected, onClick, className = '', children, buttonRef }: {
  buttonRef?: Ref<HTMLButtonElement>;
  selected: boolean; onClick?: () => void; className?: string; children: ReactNode;
}) {
  return (
    // Classes go on Item, not the button: Slot joins class lists without tailwind-merge, so Item's own
    // gap/padding/flex would otherwise win and every row grew tall and airy.
    <Item asChild size="sm" className={`v2-row relative grid w-full cursor-default gap-0 px-3 py-2 text-left text-base ${className}`}>
      <button
        ref={buttonRef}
        type="button"
        aria-current={selected ? 'true' : undefined}
        onClick={onClick}
      >
        {children}
      </button>
    </Item>
  );
}

/** Display only the extra information needed to distinguish this person's conversations. */
export type ConversationLink = Readonly<{
  id: string;
  subject: string;
  senderEmail?: string;
  stamp?: { iso: string; label: string; order?: string };
}>;

export function ConversationStamp({ stamp, showLabel }: { stamp: NonNullable<ConversationLink['stamp']>; showLabel?: boolean }) {
  return <span className="v2-quiet block text-sm whitespace-normal text-balance">
    {showLabel && 'Last message '}<time className="inline-block max-w-full" dateTime={stamp.iso}>{stamp.label}</time>{stamp.order && ' · ' + stamp.order}
  </span>;
}

export function ConversationLabel({ subject, senderEmail, stamp }: ConversationLink) {
  if (!senderEmail && !stamp) return <>{subject}</>;
  return (
    <span className="block min-w-0 text-left whitespace-normal [overflow-wrap:anywhere]">
      <span className="block">{subject}</span>
      {senderEmail && <bdi dir="ltr" className="v2-quiet block text-sm">{senderEmail}</bdi>}
      {stamp && <ConversationStamp stamp={stamp} />}
    </span>
  );
}

/** A linked line in a record (a related person, a conversation, a deal). */
export function LineButton({ onClick, ref, children }: { onClick?: () => void; ref?: Ref<HTMLButtonElement>; children: ReactNode }) {
  return (
    <Button
      variant="ghost"
      elevated={false}
      onClick={onClick}
      ref={ref}
      disabled={!onClick}
      className="h-auto w-full justify-start gap-3 rounded-none px-0 py-2.5 text-base font-normal hover:bg-transparent hover:text-primary disabled:opacity-100"
    >
      {children}
    </Button>
  );
}

// Focus the first new row by ID, even if grouping changes its position.
// Leave the keyboard alone if the reader moved on while the page loaded.
export function usePageTurn(rows: readonly { id: string }[], more: boolean | undefined, state?: 'loading' | 'failed' | 'ready') {
  const [start, setStart] = useState<number | null>(null);
  const trigger = useRef<Element | null>(null);
  const target = useRef<HTMLButtonElement>(null);
  const targetId = start === null ? null : (rows[start] ?? rows.at(-1))?.id;
  useEffect(() => {
    if (start === null || state === 'loading') return;
    if (state !== 'failed' && (rows.length > start || !more)
        && (document.activeElement === trigger.current || document.activeElement === document.body)) {
      target.current?.focus();
    }
    setStart(null);
  }, [start, state, rows.length, more]);
  return {
    targetId, target,
    load(action: () => void) {
      trigger.current = document.activeElement;
      setStart(rows.length);
      action();
    },
  };
}

export function MoreButton({ onClick, pending, children = 'Show more' }: {
  onClick: () => void; pending?: boolean; children?: ReactNode;
}) {
  return <Button variant="link" className="v2-more h-auto px-0" aria-disabled={pending}
    onClick={pending ? undefined : onClick}>{pending ? 'Loading more…' : children}</Button>;
}

/** Text actions in a record ("Open in People"). */
export function LinkButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return <Button variant="link" className="h-auto px-0" onClick={onClick}>{children}</Button>;
}

export type PipelineView = 'stages' | 'table';

export function PipelineSwitch({ view, onChange }: { view: PipelineView; onChange: (view: PipelineView) => void }) {
  const host = useRef<HTMLDivElement>(null);
  function change(next: string) {
    if (next === view || (next !== 'stages' && next !== 'table')) return;
    const desk = host.current?.closest('.v2-desk');
    onChange(next);
    // Switching layouts unmounts the old keyboard target. Stay in this window.
    requestAnimationFrame(() => {
      if (desk?.isConnected && document.activeElement === document.body) {
        desk.querySelector<HTMLButtonElement>('.v2-pipeline-switch [aria-checked="true"]')?.focus();
      }
    });
  }
  return (
    <div className="v2-pipeline-switch" ref={host}>
      <SegmentedControl label="Pipeline view" value={view} onValueChange={change}
        options={[{ value: 'stages', label: 'Stages' }, { value: 'table', label: 'Table' }]} />
    </div>
  );
}

/** A Mail-style segmented control: one pressed button in a group. */
export function Segmented<T extends string>({ label, items, value, onChange }: {
  label: string; items: readonly { value: T; label: string }[]; value: T; onChange?: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex gap-0.5 rounded-[var(--radius)] bg-muted p-0.5">
      {items.map((item) => {
        const pressed = item.value === value;
        return (
          <Button
            key={item.value}
            size="sm"
            variant={pressed ? 'outline' : 'ghost'}
            elevated={pressed}
            aria-pressed={pressed}
            onClick={pressed ? undefined : () => onChange?.(item.value)}
            disabled={!onChange && !pressed}
            className={`flex-1 ${pressed ? 'font-semibold' : 'text-muted-foreground'}`}
          >
            {item.label}
          </Button>
        );
      })}
    </div>
  );
}

/** The search box keeps its own text; Enter sends it, so a server read happens once per search. */
export function SearchField({ search, onSearch, label }: { search: string; onSearch?: (text: string) => void; label: string }) {
  const [text, setText] = useState(search);
  useEffect(() => setText(search), [search]);
  return (
    <form role="search" aria-label={label} onSubmit={(event) => { event.preventDefault(); onSearch?.(text.trim()); }}>
      <InputGroup>
        <InputGroupAddon><Search aria-hidden /></InputGroupAddon>
        <InputGroupInput
          type="search"
          placeholder="Search"
          aria-label={label}
          value={text}
          readOnly={!onSearch}
          onChange={(event) => setText(event.target.value)}
        />
      </InputGroup>
    </form>
  );
}

/**
 * Ref for a stage path (`ol.v2-path`, one row on every width). When the stages do not fit, the row scrolls sideways:
 * it keeps keyboard focus (arrow keys scroll it; render it with tabIndex={0} so it is reachable before layout) and
 * centres the current stage; when they fit it is not a tab
 * stop. Runs after layout and again when the width changes. Remount the list (a `key`) for another record.
 */
export function stagePathRef(path: HTMLOListElement | null) {
  if (!path || typeof ResizeObserver === 'undefined') return;
  const fit = () => {
    const scrolls = path.scrollWidth > path.clientWidth;
    if (!scrolls) { path.removeAttribute('tabindex'); return; }
    path.tabIndex = 0;
    const current = path.querySelector<HTMLElement>('[aria-current="step"]');
    if (current) path.scrollLeft = Math.max(0, current.offsetLeft - path.offsetLeft - (path.clientWidth - current.offsetWidth) / 2);
  };
  const watch = new ResizeObserver(fit);
  watch.observe(path);
  return () => watch.disconnect();
}
