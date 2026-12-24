import { useId, useState } from 'react';
import { Button, DatePicker, Label, RadioGroup, RadioGroupItem, Textarea } from '@djangocfg/ui-core/components';
import { PipelineSwitch, type PipelineView, LineButton, RowButton, stagePathRef } from './controls';
import { Monogram, V2Shell, initialsOf, type V2PhoneView, PhoneBack, useV2Labels } from './shell';
import { ToolbarTitle } from '@djangocfg/ui-core/components';
import { dealCountText } from './leads';
import { Notes, type NotesState } from './notes';
import { WhenPicker, dayText, type WhenChoice } from './when';

// CRM V2 Sales: deals grouped by stage in the list, the deal with its stage path in the detail.
// Structural subset of the Sales board and deal detail; the host computes order, counts and the next stage.

export type DealRow = Readonly<{
  id: string;
  name: string;
  /** People, e.g. "Anna Keller"; absent when the list read has none. */
  people?: string;
  /** Host text: next step or due day. */
  next?: string;
  /** Host text of the stage age, e.g. "4 days in stage". */
  age?: string;
  /** The next step is past its day. */
  overdue?: boolean;
}>;
export type DealStageGroup = Readonly<{
  key: string; name: string; deals: readonly DealRow[];
  /** The stage's full count when the list holds only part of it. */
  count?: number;
  /**
   * Forecast inputs from the host's board read: whether the stage is open, its weight (0–100, from the
   * deployment's pipeline configuration) and how many of its deals have a budget. Absent when the host has none.
   * No money yet: the value from budget bands waits for the deployment's band midpoints.
   */
  forecast?: Readonly<{ open: boolean; weight: number; withBudget: number }>;
}>;

export type PipelineForecast = Readonly<{ open: number; withBudget: number; expected: number }>;

/**
 * The pipeline's forecast from its stages: open deals, how many have a budget, and the expected count (each open
 * stage's deals times its weight). Null unless every stage carries forecast inputs, so a partial read never looks whole.
 */
export function pipelineForecast(stages: readonly DealStageGroup[]): PipelineForecast | null {
  if (stages.length === 0 || stages.some((stage) => !stage.forecast)) return null;
  let open = 0, withBudget = 0, expected = 0;
  for (const stage of stages) {
    const f = stage.forecast!;
    if (!f.open) continue;
    const count = stage.count ?? stage.deals.length;
    open += count;
    withBudget += f.withBudget;
    expected += count * f.weight / 100;
  }
  return { open, withBudget, expected };
}

/** One decimal, without a trailing ".0": 4.3, 2, 0. */
export const expectedText = (value: number) => (Math.round(value * 10) / 10).toString();

function stageNote(stage: DealStageGroup): string | null {
  const f = stage.forecast;
  if (!f?.open) return null;
  const count = stage.count ?? stage.deals.length;
  return [`${f.weight}% weight`, `≈${expectedText(count * f.weight / 100)} expected`,
    count ? `${f.withBudget} with a budget` : null].filter(Boolean).join(' · ');
}

/**
 * Open stages first: the closed stages (won, lost) fold into one "Closed" group at the end, but only when
 * every stage says whether it is open; without that every stage shows as it is, so no stage is folded on a guess.
 */
export function canHideClosed(stages: readonly DealStageGroup[]): boolean {
  return stages.length > 0 && stages.every((stage) => stage.forecast) && stages.some((stage) => !stage.forecast!.open);
}

export type DealListState =
  | { state: 'ready'; pipeline: string; pipelines: readonly { key: string; name: string }[]; stages: readonly DealStageGroup[] }
  | { state: 'loading' | 'unavailable' | 'denied' };

export type DealDetail = Readonly<{
  id: string;
  name: string;
  /**
   * Every stage of the pipeline in order; `current` is the deal's stage key. `outcome` other than "open" marks a final
   * stage (won, lost), which asks again before it is set.
   */
  path: readonly { key: string; name: string; outcome?: string; ownerOnly?: boolean }[];
  current: string;
  /**
   * A pause over the stage: the deal keeps its stage and comes back on `until`
   * (an ISO day); `untilText` is the host's words for it. Absent when the deal is not paused.
   */
  hold?: Readonly<{ until: string; untilText: string; reason?: string }>;
  /** The deal's next follow-up day (ISO), or null when none is set; absent when the host has no such read. */
  followUp?: string | null;
  facts: readonly { label: string; value: string }[];
  people: readonly { id: string; name: string; role: string }[];
  /** Absent when the host has no such read; the section is then not drawn. */
  conversations?: readonly { id: string; subject: string; time: string }[];
  history: readonly HistoryEntry[];
  /** A link to the full deal page, when the host has one. */
  fullHref?: string;
}>;

/**
 * One row of a record's history: a stage move or a change of fields. `who` is a
 * person or the engine ("Follow-up rules"); `changes` lists each field from → to, `hidden` when the reader lacks the
 * private grant. `undo`: the host can restore it (`ready`), it was restored (`undone`), or why not (`blocked`).
 */
export type HistoryEntry = Readonly<{
  id: string;
  text: string;
  when: string;
  who?: string;
  changes?: readonly Readonly<{ field: string; from: string; to: string; hidden?: boolean }>[];
  undo?: 'ready' | 'undone' | Readonly<{ blocked: string }>;
}>;

/** An undo the host is saving, or one it refused (nothing changed) with the reason in plain words. */
export type HistoryUndoState = Readonly<{ id: string; state: 'pending' }> | Readonly<{ id: string; state: 'refused'; reason: string }>;

/** A stage move the host is saving, one it refused because the deal changed since it was read (nothing written), or one that failed. */
export type DealMoveState =
  | Readonly<{ state: 'pending' }>
  | Readonly<{ state: 'failed'; message: string }>
  | Readonly<{ state: 'stale'; changes: readonly (readonly [string, string])[] }>;

export type DealMove = Readonly<{ stage: string; evidence: string; confirmFinal: boolean }>;

/** A pause to set (an ISO day and a reason of at most 160 characters), or `null` to end the pause now. */
export type DealPause = Readonly<{ until: string; reason: string }> | null;

export type DealDetailState =
  | { state: 'ready'; deal: DealDetail; moving?: boolean; move?: DealMoveState; holding?: boolean; undo?: HistoryUndoState; followingUp?: boolean; /** Why the last chosen day was not saved. */ followFailed?: string }
  | { state: 'empty' | 'loading' | 'unavailable' | 'denied' };

export type SalesDeskProps = {
  /** Only offered by a host that supplies both views. */
  onViewChange?: (view: PipelineView) => void;
  list: DealListState;
  selectedId?: string | null;
  detail: DealDetailState;
  phoneView?: V2PhoneView;
  onSelect?: (id: string) => void;
  onBack?: () => void;
  /**
   * Move the deal with one line of evidence; the host reviews and records it. Absent without the grant.
   * A final stage comes with `confirmFinal` only after the person's second click.
   */
  onMove?: (move: DealMove) => void;
  /** The stages the host allows as targets (default: every other stage). A final stage outside it says it needs the grant. */
  moveTargets?: readonly string[];
  /** After a refused (stale) move: read the deal again. */
  onReviewDeal?: () => void;
  /**
   * Who sets the stages marked `ownerOnly` ("Casey"); the note names them when the person may not. Default
   * "the owner".
   */
  ownerName?: string;
  /**
   * Override the next follow-up: a day from a quick choice, a typed phrase or the calendar, or none. The host
   * passes today (its clock), the day its holidays end and its quick choices. Absent without the grant.
   */
  followUp?: Readonly<{ today: string; holidaysEnd?: string; choices?: readonly WhenChoice[]; onSet: (on: string | null) => void }>;
  /** Notes beside the selected deal; absent: none to show. */
  notes?: NotesState;
  /** Restore what one history row replaced, as a new row of its own. Absent without the grant. */
  onUndo?: (id: string) => void;
  /** Pause the deal on its stage until a day, or end the pause. Absent without the grant. */
  onHold?: (pause: DealPause) => void;
  onOpenPerson?: (id: string) => void;
  onOpenConversation?: (id: string) => void;
};

export function SalesDesk(props: SalesDeskProps) {
  const labels = useV2Labels();
  const { list, selectedId = null, detail, phoneView = 'list' } = props;
  const stages = list.state === 'ready' ? list.stages : [];
  const folded = canHideClosed(stages);
  const open = folded ? stages.filter((stage) => stage.forecast!.open) : stages;
  const closed = folded ? stages.filter((stage) => !stage.forecast!.open) : [];
  const countOf = (groups: readonly DealStageGroup[]) => groups.reduce((sum, stage) => sum + (stage.count ?? stage.deals.length), 0);
  return (
    <V2Shell
      layout="records"
      phoneView={phoneView}
    >
      <section className="v2-list v2-pane" aria-label="Deals">
        <header className="v2-list-head v2-records-head">
          <PhoneBack onBack={props.onBack} label={labels.menu} />
          <ToolbarTitle title={list.state === 'ready' ? list.pipelines.find((p) => p.key === list.pipeline)?.name ?? labels.terms.pipeline : labels.terms.pipeline}
            subtitle={list.state === 'ready' ? dealCountText(countOf(stages), labels.terms) : undefined} />
          {props.onViewChange ? <PipelineSwitch view="stages" onChange={props.onViewChange} /> : null}
        </header>
        {list.state === 'ready' ? (
          <div className="v2-rows v2-pane-scroll">
            <ForecastStrip stages={list.stages} />
            {open.map((stage) => <StageGroup key={stage.key} stage={stage} selectedId={selectedId} onSelect={props.onSelect} />)}
            {closed.length > 0 ? (
              <details className="v2-closed" open={closed.some((stage) => stage.deals.some((deal) => deal.id === selectedId)) || undefined}>
                <summary className="v2-group-head">Closed<span className="v2-count">{countOf(closed)}</span></summary>
                {closed.map((stage) => <StageGroup key={stage.key} stage={stage} selectedId={selectedId} onSelect={props.onSelect} />)}
              </details>
            ) : null}
          </div>
        ) : (
          <p className="v2-list-note" role="status">
            {{ loading: `Loading ${labels.terms.deals.toLowerCase()}…`, unavailable: 'Sales is unavailable right now.', denied: 'You do not have access to Sales.' }[list.state]}
          </p>
        )}
      </section>

      <article className="v2-reader" aria-label="Deal">
        <div className="v2-toolbar v2-toolbar-plain">
          <PhoneBack onBack={props.onBack} label={labels.sections.sales} />
        </div>
        {detail.state === 'ready' ? <DealPage {...props} deal={detail.deal} moving={Boolean(detail.moving) || detail.move?.state === 'pending'} move={detail.move} holding={Boolean(detail.holding)} undo={detail.undo} followingUp={Boolean(detail.followingUp)} followFailed={detail.followFailed} /> : (
          <p className="v2-reader-note" role="status">
            {{ empty: `No ${labels.terms.deal.toLowerCase()} selected`, loading: 'Loading…', unavailable: `This ${labels.terms.deal.toLowerCase()} cannot be read right now.`, denied: `You do not have access to this ${labels.terms.deal.toLowerCase()}.` }[detail.state]}
          </p>
        )}
      </article>
    </V2Shell>
  );
}

function StageGroup({ stage, selectedId, onSelect }: { stage: DealStageGroup; selectedId: string | null; onSelect?: (id: string) => void }) {
  const labels = useV2Labels();
  const note = stageNote(stage);
  return (
    <section className="v2-group" aria-label={stage.name}>
      <h2 className="v2-group-head">{stage.name}<span className="v2-count">{stage.count ?? stage.deals.length}</span></h2>
      {note ? <p className="v2-group-note">{note}</p> : null}
      {stage.deals.length === 0 ? <p className="v2-quiet v2-group-empty">No {labels.terms.deals.toLowerCase()}</p> : (
        <ul>
          {stage.deals.map((deal) => (
            <li key={deal.id}>
              <RowButton selected={deal.id === selectedId} onClick={() => onSelect?.(deal.id)}>
                <span className="v2-row-top">
                  <strong>{deal.name}</strong>
                  {deal.age ? <time>{deal.age}</time> : null}
                </span>
                {deal.people ? <span className="v2-row-subject">{deal.people}</span> : null}
                {deal.next ? <span className="v2-row-preview">{deal.next}</span> : null}
                {deal.overdue ? <span className="text-sm font-medium text-destructive">Overdue</span> : null}
              </RowButton>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** Without money: the expected number of open deals by stage weight, and how many have a budget. */
function ForecastStrip({ stages }: { stages: readonly DealStageGroup[] }) {
  const labels = useV2Labels();
  const forecast = pipelineForecast(stages);
  if (!forecast || forecast.open === 0) return null;
  const deals = (n: number) => (n === 1 ? labels.terms.deal : labels.terms.deals).toLowerCase();
  return (
    <section className="v2-forecast" aria-label="Forecast">
      <p className="m-0">
        Forecast <strong>≈{expectedText(forecast.expected)}</strong> of {forecast.open} open {deals(forecast.open)} by stage weight
        {' · '}{forecast.withBudget} with a budget
      </p>
    </section>
  );
}

const isFinal = (stage?: { outcome?: string }) => stage?.outcome !== undefined && stage.outcome !== 'open';

/**
 * A stage move needs one line of evidence. The person picks the stage (the next one is preselected),
 * writes what was said or written and when, and moves; a final stage asks again in the same place. The host reviews
 * the move against the deal's revision; a refused one says what changed and that nothing was written.
 */
/** "A", "A and B", "A, B and C". */
const listText = (names: readonly string[]) => names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`;

function StageMove({ deal, move, moveTargets, ownerName = 'the owner', onMove, onReviewDeal, onCancel }: Pick<SalesDeskProps, 'moveTargets' | 'onReviewDeal' | 'ownerName'> & {
  deal: DealDetail; move?: DealMoveState; onMove: (move: DealMove) => void; onCancel: () => void;
}) {
  const labels = useV2Labels();
  const ids = { stage: useId(), evidence: useId(), note: useId() };
  const index = deal.path.findIndex((stage) => stage.key === deal.current);
  const allowed = (key: string) => key !== deal.current && (!moveTargets || moveTargets.includes(key));
  const preferred = deal.path.slice(index + 1).find((stage) => allowed(stage.key) && !isFinal(stage))
    ?? deal.path.find((stage) => allowed(stage.key));
  const [to, setTo] = useState(preferred?.key ?? '');
  const [evidence, setEvidence] = useState('');
  const [asked, setAsked] = useState(false);
  const target = deal.path.find((stage) => stage.key === to);
  const final = isFinal(target);
  const pending = move?.state === 'pending';
  const term = labels.terms.deal.toLowerCase();

  if (move?.state === 'stale') {
    return (
      <section className="v2-block v2-move" aria-labelledby={ids.stage}>
        <h3 id={ids.stage}>Not moved: the {term} changed</h3>
        <p className="v2-quiet">Your move and its evidence were not saved. Look at what changed, then move it again.</p>
        {move.changes.length > 0 ? (
          <dl className="v2-fields">
            {move.changes.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
          </dl>
        ) : null}
        <div className="v2-move-actions">
          {onReviewDeal ? <Button onClick={onReviewDeal}>Review the {term}</Button> : null}
          <Button variant="ghost" onClick={onCancel}>Close</Button>
        </div>
      </section>
    );
  }

  const blank = evidence.trim() === '';
  // The owner's stages this person may not set: named once, instead of a grant note per stage.
  const ownerOnly = deal.path.filter((stage) => stage.key !== deal.current && stage.ownerOnly && !allowed(stage.key));
  return (
    <section className="v2-block v2-move" aria-labelledby={ids.stage}>
      <h3 id={ids.stage}>Move to another stage</h3>
      <RadioGroup value={to} onValueChange={(key) => { setTo(key); setAsked(false); }} aria-labelledby={ids.stage} disabled={pending}>
        {deal.path.filter((stage) => stage.key !== deal.current).map((stage) => (
          <div key={stage.key} className="v2-move-stage" data-final={isFinal(stage) || undefined}>
            <RadioGroupItem id={`${ids.stage}-${stage.key}`} value={stage.key} disabled={!allowed(stage.key)} />
            <Label htmlFor={`${ids.stage}-${stage.key}`}>{stage.name}</Label>
          </div>
        ))}
      </RadioGroup>
      {ownerOnly.length > 0 ? <p className="v2-quiet">Only {ownerName} sets {listText(ownerOnly.map((stage) => stage.name))}.</p> : null}
      {deal.path.some((stage) => stage.key !== deal.current && !allowed(stage.key) && isFinal(stage) && !stage.ownerOnly) ? (
        <p className="v2-quiet">Final stages need the final-stage grant.</p>
      ) : null}
      <Label htmlFor={ids.evidence}>Evidence</Label>
      <Textarea id={ids.evidence} rows={2} value={evidence} required disabled={pending} aria-describedby={ids.note}
        placeholder="What was written or said, and when" onChange={(event) => { setEvidence(event.target.value); setAsked(false); }} />
      <p id={ids.note} className="v2-quiet">
        {final && asked
          ? `${target!.name} ends the ${term} as ${target!.outcome}. It stays in the history and can be undone.`
          : 'Saved with the move in the stage history. Undo is a reverse move with its own history row.'}
      </p>
      {move?.state === 'failed' ? <p role="alert" className="text-destructive">Not moved: {move.message}</p> : null}
      <div className="v2-move-actions">
        <Button disabled={!target || blank || pending} onClick={() => {
          if (final && !asked) { setAsked(true); return; }
          onMove({ stage: to, evidence: evidence.trim(), confirmFinal: final });
        }}>
          {pending ? 'Moving…' : final && asked ? `Yes, set ${target!.name}` : target ? `Move to ${target.name}` : 'Move'}
        </Button>
        <Button variant="ghost" onClick={onCancel} disabled={pending}>Cancel</Button>
      </div>
    </section>
  );
}

/** An ISO day in the browser's own calendar, never shifted by its time zone. */
const isoDay = (day: Date) => `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`;
const fromIso = (iso: string) => { const [y, m, d] = iso.split('-').map(Number); return new Date(y!, m! - 1, d!); };

/**
 * Pause a deal on its stage: a day it comes back and why. The stage, its path and its forecast
 * weight stay; the deal's next follow-up becomes that day. One form for a new pause and a changed one.
 */
function PauseForm({ deal, holding, onHold, onCancel }: { deal: DealDetail; holding: boolean; onHold: (pause: DealPause) => void; onCancel: () => void }) {
  const ids = { title: useId(), until: useId(), reason: useId() };
  const term = useV2Labels().terms.deal.toLowerCase();
  const [until, setUntil] = useState<Date | undefined>(deal.hold ? fromIso(deal.hold.until) : undefined);
  const [reason, setReason] = useState(deal.hold?.reason ?? '');
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return (
    <section className="v2-block v2-move" aria-labelledby={ids.title}>
      <h3 id={ids.title}>{deal.hold ? 'Change the pause' : `Pause this ${term}`}</h3>
      <p className="v2-quiet">It keeps its stage and comes back on that day as a follow-up.</p>
      <Label id={ids.until}>Back on</Label>
      <div role="group" aria-labelledby={ids.until}>
        <DatePicker value={until} onChange={setUntil} fromDate={today} disabled={holding} placeholder="Pick a day" />
      </div>
      <Label htmlFor={ids.reason}>Why</Label>
      <Textarea id={ids.reason} rows={2} maxLength={160} value={reason} disabled={holding}
        placeholder="For example: after the holidays" onChange={(event) => setReason(event.target.value)} />
      <div className="v2-move-actions">
        <Button disabled={!until || holding} onClick={() => until && onHold({ until: isoDay(until), reason: reason.trim() })}>
          {holding ? 'Saving…' : 'Pause'}
        </Button>
        <Button variant="ghost" onClick={onCancel} disabled={holding}>Cancel</Button>
      </div>
    </section>
  );
}

/**
 * The record's history, newest first: stage moves and field changes in one list, each with who, when and what it
 * replaced. An undo is a new row; a row that cannot be undone says why, so the person knows what to undo first.
 */
function History({ entries, undo, onUndo }: { entries: readonly HistoryEntry[]; undo?: HistoryUndoState; onUndo?: (id: string) => void }) {
  const busy = undo?.state === 'pending';
  return (
    <section className="v2-block" aria-label="History">
      <h3>History</h3>
      <ol className="v2-history">
        {entries.map((event) => (
          <li key={event.id}>
            <span className="v2-history-main">
              <span>{event.text}</span>
              {event.changes?.length ? (
                <ul className="v2-history-changes" aria-label="Changed fields">
                  {event.changes.map((change) => (
                    <li key={change.field}>{change.field}: {change.hidden ? 'hidden' : <>{change.from || 'empty'} → {change.to || 'empty'}</>}</li>
                  ))}
                </ul>
              ) : null}
              {event.undo === 'undone' ? <span className="v2-quiet">Undone</span> : null}
              {typeof event.undo === 'object' ? <span className="v2-quiet">Cannot undo: {event.undo.blocked}</span> : null}
              {undo?.id === event.id && undo.state === 'refused' ? <span role="alert" className="text-destructive">Not undone: {undo.reason}</span> : null}
            </span>
            <span className="v2-history-side">
              <time>{event.who ? `${event.who} · ${event.when}` : event.when}</time>
              {event.undo === 'ready' && onUndo ? (
                <Button variant="ghost" size="sm" disabled={busy} aria-label={`Undo: ${event.text}`} onClick={() => onUndo(event.id)}>
                  {busy && undo?.id === event.id ? 'Undoing…' : 'Undo'}
                </Button>
              ) : null}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function DealPage({ deal, moving, move, moveTargets, ownerName, onMove, onHold, onUndo, followUp, onReviewDeal, onOpenPerson, onOpenConversation, holding = false, undo, followingUp = false, followFailed, notes }: SalesDeskProps & {
  deal: DealDetail; moving: boolean; move?: DealMoveState; holding?: boolean; undo?: HistoryUndoState; followingUp?: boolean; followFailed?: string;
}) {
  const labels = useV2Labels();
  // The form belongs to the stage it was opened at: once the move lands (a new stage), it closes by itself.
  const at = `${deal.id}:${deal.current}`;
  const [openAt, setOpenAt] = useState<string | null>(null);
  const choosing = openAt === at;
  // The pause form closes once the saved pause (or its end) comes back from the host.
  const holdAt = `${deal.id}:${deal.hold?.until ?? ''}:${deal.hold?.reason ?? ''}`;
  const [pauseAt, setPauseAt] = useState<string | null>(null);
  const pausing = pauseAt === holdAt;
  // The follow-up form closes once the saved day comes back from the host.
  const followAt = `${deal.id}:${deal.followUp ?? ''}`;
  const [followOpenAt, setFollowOpenAt] = useState<string | null>(null);
  const following = followOpenAt === followAt;
  const index = deal.path.findIndex((stage) => stage.key === deal.current);
  const current = deal.path[index];
  const canMove = Boolean(onMove) && deal.path.some((stage) => stage.key !== deal.current && (!moveTargets || moveTargets.includes(stage.key)));
  return (
    <div className="v2-record">
      <header className="v2-record-title">
        <h2>{deal.name}</h2>
        {current ? <p className="v2-status"><span aria-hidden className="v2-dot v2-dot-accent" />{current.name}
          {deal.hold ? <span>· On hold until {deal.hold.untilText}{deal.hold.reason ? ` · ${deal.hold.reason}` : ''}</span> : null}</p> : null}
      </header>

      <ol key={`${deal.id}:${deal.current}`} className="v2-path" aria-label="Stages" tabIndex={0} ref={stagePathRef}>
        {deal.path.map((stage, position) => (
          <li
            key={stage.key}
            data-state={position < index ? 'done' : position === index ? 'current' : 'later'}
            aria-current={position === index ? 'step' : undefined}
          >
            {stage.name}
          </li>
        ))}
      </ol>

      {onMove && (choosing || move) ? (
        <StageMove key={`move:${at}`} deal={deal} move={move} moveTargets={moveTargets} ownerName={ownerName}
          onMove={onMove} onReviewDeal={onReviewDeal} onCancel={() => setOpenAt(null)} />
      ) : onHold && pausing ? (
        <PauseForm key={`pause:${holdAt}`} deal={deal} holding={holding} onHold={onHold} onCancel={() => setPauseAt(null)} />
      ) : canMove || onHold ? (
        // Its own bar, not Mail's reply bar: the phone hides that one (Mail answers from its toolbar), a deal does not.
        <div className="v2-move-bar v2-move-actions">
          {canMove ? <Button onClick={() => setOpenAt(at)} disabled={moving || holding}>{moving ? 'Moving…' : 'Move…'}</Button> : null}
          {onHold && current?.outcome === 'open' ? (deal.hold ? <>
            <Button variant="ghost" onClick={() => onHold(null)} disabled={holding || moving}>{holding ? 'Saving…' : 'Resume now'}</Button>
            <Button variant="ghost" onClick={() => setPauseAt(holdAt)} disabled={holding || moving}>Change the pause…</Button>
          </> : <Button variant="ghost" onClick={() => setPauseAt(holdAt)} disabled={holding || moving}>Pause…</Button>) : null}
        </div>
      ) : null}

      {followUp && deal.followUp !== undefined ? (following ? (
        <WhenPicker key={`follow:${followAt}`} title="Next follow-up" today={followUp.today} holidaysEnd={followUp.holidaysEnd}
          choices={followUp.choices} current={deal.followUp} action="Follow up" busy={followingUp} onPick={(day) => followUp.onSet(day)}
          clear={deal.followUp ? { label: 'No follow-up', onClear: () => followUp.onSet(null) } : undefined} onCancel={() => setFollowOpenAt(null)} />
      ) : (
        <p className="v2-status">
          Next follow-up: {deal.followUp ? dayText(deal.followUp, followUp.today) : 'none'}
          <Button variant="link" size="sm" className="h-auto px-0" disabled={followingUp} onClick={() => setFollowOpenAt(followAt)}>Change…</Button>
        </p>
      )) : null}
      {followUp && followFailed ? <p role="alert" className="text-destructive">Day not saved: {followFailed}</p> : null}

      {deal.facts.length > 0 ? (
        <dl className="v2-fields">
          {deal.facts.map((fact) => (
            <div key={fact.label}>
              <dt>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      <section className="v2-block" aria-label={labels.sections.people}>
        <h3>{labels.sections.people}</h3>
        <ul className="v2-lines">
          {deal.people.map((person) => (
            <li key={person.id}>
              <LineButton onClick={onOpenPerson && (() => onOpenPerson(person.id))}>
                <Monogram initials={initialsOf(person.name)} size="small" />
                <span className="v2-line-main">{person.name}</span>
                <span className="v2-quiet">{person.role}</span>
              </LineButton>
            </li>
          ))}
        </ul>
      </section>

      {notes ? <Notes notes={notes} at={deal.id} /> : null}

      {deal.conversations ? <section className="v2-block" aria-label="Conversations">
        <h3>Conversations</h3>
        {deal.conversations.length === 0 ? <p className="v2-quiet">No conversations yet.</p> : (
          <ul className="v2-lines">
            {deal.conversations.map((item) => (
              <li key={item.id}>
                <LineButton onClick={onOpenConversation && (() => onOpenConversation(item.id))}>
                  <span className="v2-line-main">{item.subject}</span>
                  <time>{item.time}</time>
                </LineButton>
              </li>
            ))}
          </ul>
        )}
      </section> : null}

      {deal.fullHref ? <Button asChild variant="link" className="v2-more h-auto justify-self-start px-0"><a href={deal.fullHref}>Open the full deal</a></Button> : null}

      {deal.history.length > 0 ? <History entries={deal.history} undo={undo} onUndo={onUndo} /> : null}
    </div>
  );
}
