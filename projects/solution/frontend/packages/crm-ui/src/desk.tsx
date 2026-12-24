import './crm.css';
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react';
import { Button, ButtonLink, Status } from '@djangocfg/ui-core';
import { ArrowLeft, ArrowRight } from 'lucide-react';

// Realty desk "What I owe" (RD-20, RD-21) on the flow of the advisor's working desk (RD-19).
// Structural copies of the Core development contract (`profiles/obligations.ts`): the package imports
// neither the profiles nor the Web app. The host computes counts, order and gates through Core.

export type DeskFilter = 'today' | 'reply' | 'promised' | 'followup' | 'waiting';
export type DeskCount = { state: 'known' | 'at_least'; value: number } | { state: 'unknown' };
export type DeskGate = 'allowed' | 'blocked' | 'unknown';
export type DeskTab = 'thread' | 'dossier' | 'deal' | 'timeline';

export type DeskRow = Readonly<{
  id: string;
  name: string;
  /** Host text: kind, age or due, subject, "Draft ready". Core reads no clock. */
  meta: string;
}>;

export type DeskQueueState =
  | { state: 'ready'; rows: readonly DeskRow[] }
  | { state: 'loading' | 'unavailable' | 'denied' };

export type DeskTabContent = { state: 'ready'; content: ReactNode } | { state: 'incomplete' | 'unavailable' };

export type DeskPerson = Readonly<{
  name: string;
  /** Quiet line: role, stage, lead score with its source. */
  line: string;
  outreach: DeskGate;
  followUp: DeskGate;
  why: string;
  tabs: Readonly<Record<DeskTab, DeskTabContent>>;
}>;

export type DeskCommand = Readonly<{
  id: string;
  label: string;
  detail: string;
  /** The restriction the command touches; `null` for the advisor's own record (a task marked done). */
  gate: 'outreach' | 'followUp' | null;
}>;

export type DeskWork =
  | Readonly<{
      kind: 'draft';
      versions: readonly { id: string; label: string }[];
      version: string;
      to: string;
      text: string;
      checks: readonly (readonly [label: string, value: string])[];
      note?: string;
    }>
  | Readonly<{
      kind: 'commands';
      title: string;
      facts: readonly (readonly [label: string, value: string])[];
      commands: readonly DeskCommand[];
      /** The one filled command. */
      primary?: string;
      note?: string;
    }>;

export type DeskView = 'list' | 'person' | 'work';

export type ObligationDeskProps = {
  title: string;
  lead: string;
  example?: boolean;
  counts: Readonly<Record<DeskFilter, DeskCount>>;
  filter: DeskFilter;
  /** Why some counts are not known (a source that could not be read). */
  notice?: string | null;
  queue: DeskQueueState;
  selectedId?: string | null;
  person?: DeskPerson | null;
  work?: DeskWork | null;
  /** The phone's first view; at 1440 every column shows. */
  initialView?: DeskView;
  initialTab?: DeskTab;
  onFilter?: (filter: DeskFilter) => void;
  onSelect?: (id: string) => void;
  onVersion?: (id: string) => void;
  onReview?: () => void;
  onCommand?: (id: string) => void;
  onRetry?: () => void;
  /** Address supplied by the host, no route owned by Core UI. */
  chooseProjectHref?: string;
  onChooseProject?: () => void;
};

const filters: readonly [DeskFilter, string][] = [
  ['today', 'Owed today'], ['reply', 'Needs reply'], ['promised', 'Promised'], ['followup', 'Follow-up due'], ['waiting', 'Waiting on them'],
];
const filterLabel = Object.fromEntries(filters) as Record<DeskFilter, string>;
const tabs: readonly [DeskTab, string][] = [['thread', 'Thread'], ['dossier', 'Dossier'], ['deal', 'Deal'], ['timeline', 'Timeline']];

export function deskCountText(count: DeskCount) {
  return count.state === 'known' ? String(count.value) : count.state === 'at_least' ? `at least ${count.value}` : 'unknown';
}

function gateText(kind: 'Outreach' | 'Follow-up', gate: DeskGate) {
  if (gate === 'allowed') return `${kind} allowed`;
  if (gate === 'unknown') return `${kind} not confirmed`;
  return kind === 'Outreach' ? 'Outreach blocked: do not contact' : 'Follow-up blocked';
}

const phone = '(max-width: 768px)';

function useFocusOnChange(key: unknown) {
  const ref = useRef<HTMLHeadingElement>(null);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    // Only the view being entered takes focus, and only on the phone, where views replace each other.
    // At 1440 every column stays on screen, so focus stays on the control the advisor used.
    if (key !== null && window.matchMedia(phone).matches) ref.current?.focus();
  }, [key]);
  return ref;
}

function Counters({ counts, filter, onFilter }: Pick<ObligationDeskProps, 'counts' | 'filter' | 'onFilter'>) {
  return (
    <nav className="crm-desk-counters" aria-label="What I owe">
      {filters.map(([key, label]) => {
        const count = counts[key];
        return (
          <Button variant="ghost" key={key} type="button" className="crm-desk-counter" aria-pressed={key === filter}
            data-count={key} data-state={count.state} onClick={() => onFilter?.(key)}>
            <span className="crm-desk-count">{deskCountText(count)}</span>
            <span>{label}</span>
          </Button>
        );
      })}
    </nav>
  );
}

function Queue(props: ObligationDeskProps & { onOpen: (id: string) => void }) {
  const { queue, counts, filter, selectedId, onOpen, onRetry, chooseProjectHref, onChooseProject } = props;
  const id = useId();
  const heading = `${filterLabel[filter]} · ${deskCountText(counts[filter])}`;
  if (queue.state !== 'ready') {
    const copy = {
      loading: ['Checking what you owe', 'The authorized sources are being read.'],
      unavailable: ['What I owe is unavailable', 'The queue could not be read.'],
      denied: ['Project access ended', null],
    }[queue.state];
    return (
      <section className="crm-desk-queue crm-coverage" aria-labelledby={id}>
        <h2 id={id}>{copy[0]}</h2>
        {copy[1] && <Status role="status" className="crm-queue-status">{copy[1]}</Status>}
        {queue.state === 'unavailable' && onRetry && <Button type="button" variant="outline" onClick={onRetry}>Retry</Button>}
        {queue.state === 'denied' && (chooseProjectHref ? <ButtonLink href={chooseProjectHref} prefetch={false} variant="outline">Choose project</ButtonLink> : onChooseProject ? <Button type="button" variant="outline" onClick={onChooseProject}>Choose project</Button> : null)}
      </section>
    );
  }
  return (
    <section className="crm-desk-queue" aria-labelledby={id}>
      <h2 id={id}>{heading}</h2>
      {queue.rows.length > 0 && <p className="crm-meta crm-desk-keys">J and K move · R reviews the draft · D done and next</p>}
      {queue.rows.length === 0 ? (
        <p className="crm-meta" data-provisional="copy">
          {counts[filter].state === 'known'
            ? 'Nothing is owed here. Every source was checked.'
            : 'Nothing could be read here. The list may be incomplete.'}
        </p>
      ) : (
        <ul className="crm-desk-rows" aria-labelledby={id} aria-keyshortcuts="J K">
          {queue.rows.map(row => (
            <li key={row.id}>
              <Button variant="ghost" type="button" className="crm-desk-row" data-item={row.id}
                aria-current={row.id === selectedId ? 'true' : undefined} onClick={() => onOpen(row.id)}>
                <strong>{row.name}</strong>
                <span className="crm-meta">{row.meta}</span>
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Tabs({ person, initialTab }: { person: DeskPerson; initialTab: DeskTab }) {
  const id = useId();
  const [tab, setTab] = useState<DeskTab>(initialTab);
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const move = (event: KeyboardEvent) => {
    const index = tabs.findIndex(([key]) => key === tab);
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = tabs[(index + step + tabs.length) % tabs.length]![0];
    setTab(next);
    refs.current[next]?.focus();
  };
  const content = person.tabs[tab];
  return (
    <>
      <div role="tablist" aria-label={`About ${person.name}`} className="crm-desk-tabs" onKeyDown={move}>
        {tabs.map(([key, label]) => (
          <Button variant="ghost" key={key} ref={node => { refs.current[key] = node; }} type="button" role="tab"
            id={`${id}-${key}`} aria-controls={`${id}-panel`} aria-selected={key === tab} tabIndex={key === tab ? 0 : -1}
            onClick={() => setTab(key)}>
            {label}
          </Button>
        ))}
      </div>
      <div role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-${tab}`} className="crm-desk-panel" tabIndex={0}>
        {content.state === 'ready' ? content.content : (
          <p className="crm-meta" data-provisional="copy">
            {content.state === 'incomplete' ? 'Only part of this could be read.' : 'This could not be read.'}
          </p>
        )}
      </div>
    </>
  );
}

function PersonColumn({ person, selectedId, initialTab, headingRef, back, forward }: {
  person: DeskPerson | null | undefined; selectedId: string | null | undefined; initialTab: DeskTab;
  headingRef: RefObject<HTMLHeadingElement | null>; back: ReactNode; forward: ReactNode;
}) {
  const id = useId();
  if (!person) {
    // Nothing chosen yet, or an item with no linked person (Core allows `contactId: null`).
    return (
      <section className="crm-desk-person crm-desk-idle" aria-labelledby={id}>
        {selectedId && back}
        <h2 id={id} ref={headingRef} tabIndex={-1} className="crm-desk-quiet">{selectedId ? 'No person linked' : 'Person'}</h2>
        <p className="crm-meta" data-provisional="copy">
          {selectedId ? 'This item is not linked to a person.' : 'Choose an item to see why it is here.'}
        </p>
        {selectedId && forward}
      </section>
    );
  }
  const blocked = person.outreach !== 'allowed' || person.followUp !== 'allowed';
  return (
    <section className="crm-desk-person" aria-labelledby={id}>
      {back}
      <h2 id={id} ref={headingRef} tabIndex={-1} className="crm-desk-name">{person.name}</h2>
      <p className="crm-meta">{person.line}</p>
      <p className="crm-desk-restrictions" data-blocked={blocked ? 'true' : undefined}>
        {gateText('Outreach', person.outreach)} · {gateText('Follow-up', person.followUp)}
      </p>
      <section className="crm-desk-why" aria-labelledby={`${id}-why`}>
        <h3 id={`${id}-why`}>Why this is here</h3>
        <p>{person.why}</p>
      </section>
      <Tabs key={selectedId ?? person.name} person={person} initialTab={initialTab} />
      {forward}
    </section>
  );
}

function Fields({ facts }: { facts: readonly (readonly [string, string])[] }) {
  return (
    <dl className="crm-desk-fields">
      {facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
  );
}

function NoReply({ person, gate }: { person: DeskPerson | null | undefined; gate: 'outreach' | 'followUp' }) {
  const state = person ? person[gate] : 'unknown';
  const lifting = ['Lifting it', 'Goes through restriction review, never a one-click untick.'] as const;
  const facts: (readonly [string, string])[] = state !== 'blocked'
    ? [['Restrictions not confirmed', 'Nothing that reaches this person is shown until the record confirms it is allowed.']]
    : gate === 'outreach'
      ? [['Outreach blocked', 'No draft is prepared for a person who must not be contacted.'], lifting]
      : [['Follow-up blocked', 'No follow-up is proposed for a person who asked not to be followed up.'], lifting];
  return (
    <section className="crm-desk-block" aria-label="No reply from the desk">
      <h2>No reply from the desk</h2>
      <Fields facts={facts} />
    </section>
  );
}

/** Commands the component may offer: the advisor's own record, or a gate the record confirms allowed. */
function allowedCommands(work: Extract<DeskWork, { kind: 'commands' }>, person: DeskPerson | null | undefined) {
  return work.commands.filter(command => command.gate === null || person?.[command.gate] === 'allowed');
}

function WorkColumn(props: ObligationDeskProps & { headingRef: RefObject<HTMLHeadingElement | null>; back: ReactNode }) {
  const { work, person, onVersion, onReview, onCommand, headingRef, back } = props;
  const id = useId();
  if (!work) return <section className="crm-desk-work crm-desk-idle" aria-label="Work" />;
  if (work.kind === 'draft') {
    // The gate is the component's: a draft is shown only when outreach is confirmed allowed.
    if (person?.outreach !== 'allowed') return <section className="crm-desk-work">{back}<NoReply person={person} gate="outreach" /></section>;
    const version = work.versions.find(item => item.id === work.version);
    return (
      <section className="crm-desk-work" aria-labelledby={id}>
        {back}
        <h2 id={id} ref={headingRef} tabIndex={-1}>Draft{version ? ` · ${version.label}` : ''}</h2>
        <div className="crm-desk-versions" role="group" aria-label="Version">
          {work.versions.map(item => (
            <Button key={item.id} type="button" variant="ghost" aria-pressed={item.id === work.version} onClick={() => onVersion?.(item.id)}>
              {item.label}
            </Button>
          ))}
        </div>
        <Fields facts={[['To · Subject', work.to]]} />
        <div className="crm-desk-text">
          <h3>Text</h3>
          <p>{work.text}</p>
        </div>
        <section className="crm-desk-checks" aria-labelledby={`${id}-checks`}>
          <h3 id={`${id}-checks`}>Checks before review</h3>
          <Fields facts={work.checks} />
        </section>
        {onReview && <Button type="button" className="crm-desk-primary" aria-keyshortcuts="R" onClick={onReview}>Review draft</Button>}
        {work.note && <p className="crm-meta crm-desk-note">{work.note}</p>}
      </section>
    );
  }
  // Commands on the advisor's own record need no person; any that reach the person need its gate allowed.
  const allowed = allowedCommands(work, person);
  if (allowed.length === 0 && work.commands.length > 0) {
    const gate = work.commands.some(command => command.gate === 'outreach') ? 'outreach' : 'followUp';
    return <section className="crm-desk-work">{back}<NoReply person={person} gate={gate} /></section>;
  }
  const primary = allowed.find(command => command.id === work.primary);
  const others = allowed.filter(command => command !== primary);
  return (
    <section className="crm-desk-work" aria-label="Work">
      {back}
      <section className="crm-desk-block" aria-labelledby={id}>
        <h2 id={id} ref={headingRef} tabIndex={-1}>{work.title}</h2>
        <Fields facts={work.facts} />
      </section>
      {allowed.length > 0 && (
        <section className="crm-desk-commands" aria-labelledby={`${id}-commands`}>
          <h3 id={`${id}-commands`}>Proposed commands</h3>
          <Fields facts={allowed.map(command => [command.label, command.detail] as const)} />
          <div className="crm-desk-actions">
            {primary && onCommand && (
              <Button type="button" className="crm-desk-primary" aria-keyshortcuts="D" onClick={() => onCommand(primary.id)}>{primary.label}</Button>
            )}
            {onCommand && others.map(command => (
              <Button key={command.id} type="button" variant="ghost" onClick={() => onCommand(command.id)}>{command.label}</Button>
            ))}
          </div>
        </section>
      )}
      {work.note && <p className="crm-meta crm-desk-note">{work.note}</p>}
    </section>
  );
}

/** Keys at the desk: J and K move through the queue, R reviews the draft, D runs the filled command and moves on. */
function useDeskKeys(props: ObligationDeskProps) {
  const { queue, selectedId, person, work, onSelect, onReview, onCommand } = props;
  const rows = queue.state === 'ready' ? queue.rows : null;
  // The same gates as the columns: no key reaches a draft or a command the screen would not show.
  const review = work?.kind === 'draft' && person?.outreach === 'allowed' ? onReview : undefined;
  const primary = work?.kind === 'commands' ? allowedCommands(work, person).find(command => command.id === work.primary) : undefined;
  useEffect(() => {
    if (!rows) return undefined;
    const press = (event: globalThis.KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.altKey || event.ctrlKey || event.metaKey) return;
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]')) return;
      const index = rows.findIndex(row => row.id === selectedId);
      const key = event.key.toLowerCase();
      if (key === 'j' || key === 'k') {
        const next = index === -1 ? rows[key === 'j' ? 0 : rows.length - 1] : rows[index + (key === 'j' ? 1 : -1)];
        if (next && onSelect) { event.preventDefault(); onSelect(next.id); }
      } else if (key === 'r' && review) {
        event.preventDefault();
        review();
      } else if (key === 'd' && primary && onCommand) {
        event.preventDefault();
        // The next item is taken before the command, whose host re-reads the queue.
        const next = rows[index + 1];
        onCommand(primary.id);
        if (next && onSelect) onSelect(next.id);
      }
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [rows, selectedId, review, primary, onCommand, onSelect]);
}

export function ObligationDesk(props: ObligationDeskProps) {
  const { title, lead, example = false, counts, filter, notice, person, work, selectedId, initialView = 'list',
    initialTab = 'thread', onFilter, onSelect } = props;
  const [view, setView] = useState<DeskView>(initialView);
  useDeskKeys(props);
  const personHeading = useFocusOnChange(view === 'person' ? `person-${selectedId}` : null);
  const workHeading = useFocusOnChange(view === 'work' ? `work-${selectedId}` : null);
  const listHeading = useFocusOnChange(view === 'list' ? 'list' : null);
  const open = (id: string) => { onSelect?.(id); setView('person'); };
  const backTo = (target: DeskView, label: string) => (
    <Button type="button" variant="ghost" className="crm-desk-back" onClick={() => setView(target)}>
      <ArrowLeft aria-hidden="true" />{label}
    </Button>
  );
  return (
    <div className="crm-desk-page" data-view={props.queue.state === 'ready' ? view : 'list'}>
      <header className="crm-page-head">
        <div>
          <h1 ref={listHeading} tabIndex={-1}>{title}</h1>
          <p className="crm-meta">{lead}</p>
        </div>
        {example && <span className="crm-example">Example data</span>}
      </header>
      {props.queue.state !== 'ready' ? (
        // Nothing read yet, or no longer permitted: no counts, person or work are shown.
        <div className="crm-desk" data-view="list"><Queue {...props} onOpen={open} /></div>
      ) : (
      <div className="crm-desk" data-view={view}>
        <div className="crm-desk-top">
          <Counters counts={counts} filter={filter} onFilter={next => { onFilter?.(next); setView('list'); }} />
          {notice && <p className="crm-desk-notice" role="status">{notice}</p>}
        </div>
        <Queue {...props} onOpen={open} />
        <PersonColumn person={person} selectedId={selectedId} initialTab={initialTab} headingRef={personHeading}
          back={backTo('list', `Back to ${filterLabel[filter]}`)}
          forward={work ? (
            <Button type="button" variant="ghost" className="crm-desk-forward" onClick={() => setView('work')}>
              {work.kind === 'draft' ? 'Open the draft' : 'Open the commands'}<ArrowRight aria-hidden="true" />
            </Button>
          ) : null} />
        <WorkColumn {...props} headingRef={workHeading}
          back={selectedId ? backTo('person', person ? `Back to ${person.name}` : 'Back to the item') : null} />
      </div>
      )}
    </div>
  );
}
