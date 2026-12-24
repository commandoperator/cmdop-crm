import { useEffect, useId, useRef, useState, type ReactNode, type Ref } from 'react';
import { Button, ButtonLink, Status } from '@djangocfg/ui-core';
import { ArrowLeft } from 'lucide-react';

import { deskCountText, type DeskCount, type DeskGate } from './desk';

// Realty sales: leads, convert, pipeline, stage move, deal, the desk's Deal tab.
// Structural copies of the generated `crm` sales models (LeadCard, LeadDetail, Board, DealCard, DealDetail, SalesAccess);
// stories assert the generated types assign to them. The package reads no clock: the host passes `SalesText`.
// Commands carry no command id or revision here: the host adds both and re-reads after every answer.

export type SalesLeadStatus = 'new' | 'contacted' | 'qualified' | 'not_now' | 'spam' | 'converted';
export type SalesOutcome = 'open' | 'won' | 'lost';
export type SalesGrant = Readonly<{ read: boolean; change: boolean; final: boolean }>;

export type SalesLeadCard = Readonly<{
  id: string; name: string; status: SalesLeadStatus; receivedAt: string; source: string; form: string;
  intakeEmail: string; contactId: string | null; dealId: string | null; version: number;
}>;
export type SalesLeadDetail = Readonly<{
  lead: SalesLeadCard; intakePhone: string; intakeCompany: string; message: string;
  adConsent: boolean | null; nextStepOn: string | null;
  contactChannel: string; contactHandle: string; replySubject: string; replyText: string; replyAuthor: string; replyPreparedAt: string | null; details: Readonly<Record<string, string>>; doNotContact: boolean;
  match: Readonly<{ contactId: string; name: string; by: 'email' | 'phone'; present: boolean; openDeal: Readonly<{ id: string; name: string; stage: string }> | null }> | null; pipelines: readonly Readonly<{ key: string; name: string; firstStage: string }>[];
}>;
export type SalesDealCard = Readonly<{
  id: string; name: string; stage: string; budgetBand: string; closeProbability: number | null;
  nextFollowUpOn: string | null; version: number;
}>;
export type SalesStage = Readonly<{
  key: string; name: string; outcome: SalesOutcome; weight: number; count: number; withBudget: number;
  deals: readonly SalesDealCard[]; truncated: boolean;
}>;
export type SalesBoard = Readonly<{ pipeline: string; pipelines: readonly { key: string; name: string }[]; stages: readonly SalesStage[] }>;
export type SalesStageEvent = Readonly<{
  id: number; fromStage: string | null; toStage: string; evidence: string; at: string; reverses: number | null;
}>;
export type SalesDealDetail = Readonly<{
  deal: SalesDealCard; pipeline: string; outcome: SalesOutcome; nextStep: string; stageEvidence: string;
  closingOn: string | null; onHoldUntil: string | null; product: readonly string[]; area: string; probabilityReason: string;
  participants: readonly { contactId: string; name: string; role: string }[];
  history: readonly SalesStageEvent[]; leadIds: readonly string[];
}>;

/** Host text for times: the host owns the clock, so stories stay deterministic. */
export type SalesText = Readonly<{
  /** A received or changed moment, e.g. "1 h ago". */
  when: (iso: string) => string;
  /** A day or its absence, e.g. "in 3 days", "5 days ago (overdue)", "Not set". */
  day: (date: string | null) => string;
}>;

/** What the host read about the person behind a lead or deal. Each part may be missing. */
export type SalesClient = Readonly<{
  /** A proposed contact by intake email; never linked until the advisor converts. */
  match?: Readonly<{ id: string; name: string; how: string }> | null;
  outreach: DeskGate;
  followUp: DeskGate;
  score?: string;
  summary?: string;
}>;

export type SalesFilter = Exclude<SalesLeadStatus, 'converted'> | 'all';

const phone = '(max-width: 768px)';
const statusLabel: Record<SalesLeadStatus, string> = {
  new: 'New', contacted: 'Contacted', qualified: 'Qualified', not_now: 'Not now', spam: 'Spam', converted: 'Converted',
};
const filters: readonly SalesFilter[] = ['new', 'contacted', 'qualified', 'not_now', 'all'];
const filterLabel = (filter: SalesFilter) => (filter === 'all' ? 'All' : statusLabel[filter]);
/** Status changes the advisor may set by hand; `converted` comes only from Convert. */
const settable: readonly Exclude<SalesLeadStatus, 'converted'>[] = ['contacted', 'qualified', 'not_now', 'spam'];

function gateText(kind: 'Outreach' | 'Follow-up', gate: DeskGate) {
  if (gate === 'allowed') return `${kind} allowed`;
  if (gate === 'unknown') return `${kind} not confirmed`;
  return kind === 'Outreach' ? 'Outreach blocked: do not contact' : 'Follow-up blocked';
}

function Fields({ facts }: { facts: readonly (readonly [string, ReactNode])[] }) {
  return (
    <dl className="crm-desk-fields crm-sales-fields">
      {facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
  );
}

function Block({ title, children, headingRef }: { title: string; children: ReactNode; headingRef?: Ref<HTMLHeadingElement> }) {
  const id = useId();
  return (
    <section className="crm-desk-block crm-sales-block" aria-labelledby={id}>
      <h2 id={id} ref={headingRef} tabIndex={headingRef ? -1 : undefined}>{title}</h2>
      {children}
    </section>
  );
}

function Head({ title, lead, example, back, headingRef }: {
  title: string; lead: string; example?: boolean; back?: ReactNode; headingRef?: Ref<HTMLHeadingElement>;
}) {
  return (
    <header className="crm-page-head crm-sales-head">
      <div>
        {back}
        <h1 ref={headingRef} tabIndex={-1}>{title}</h1>
        <p className="crm-meta">{lead}</p>
      </div>
      {example && <span className="crm-example">Example data</span>}
    </header>
  );
}

function BackButton({ label, onClick, href, phoneOnly = false }: { label: string; onClick?: () => void; href?: string; phoneOnly?: boolean }) {
  if (href) return (
    <ButtonLink variant="ghost" prefetch={false} className={phoneOnly ? 'crm-sales-back crm-sales-phone' : 'crm-sales-back'} href={href}>
      <ArrowLeft aria-hidden="true" />{label}
    </ButtonLink>
  );
  if (!onClick) return null;
  return (
    <Button type="button" variant="ghost" className={phoneOnly ? 'crm-sales-back crm-sales-phone' : 'crm-sales-back'} onClick={onClick}>
      <ArrowLeft aria-hidden="true" />{label}
    </Button>
  );
}

function Unread({ state, what, onRetry, chooseProjectHref, onChooseProject }: {
  state: 'loading' | 'unavailable' | 'denied'; what: string; onRetry?: () => void; chooseProjectHref?: string; onChooseProject?: () => void;
}) {
  const id = useId();
  const copy = {
    loading: [`Reading ${what}`, 'The project is being read.'],
    unavailable: [`${what[0]!.toUpperCase()}${what.slice(1)} unavailable`, 'This could not be read.'],
    denied: ['Project access ended', null],
  }[state];
  return (
    <section className="crm-coverage" aria-labelledby={id}>
      <h2 id={id}>{copy[0]}</h2>
      {copy[1] && <Status role="status" className="crm-queue-status">{copy[1]}</Status>}
      {state === 'unavailable' && onRetry && <Button type="button" variant="outline" onClick={onRetry}>Retry</Button>}
      {state === 'denied' && (chooseProjectHref ? <ButtonLink href={chooseProjectHref} prefetch={false} variant="outline">Choose project</ButtonLink> : onChooseProject ? <Button type="button" variant="outline" onClick={onChooseProject}>Choose project</Button> : null)}
    </section>
  );
}

function ReadOnly() {
  return <p className="crm-meta crm-desk-note" data-provisional="copy">You can read sales here. Changes need the sales change grant.</p>;
}

/** Focus the heading of the view being entered, on the phone only (as the desk does). */
function useFocusOnChange(key: unknown) {
  const ref = useRef<HTMLHeadingElement>(null);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    if (key !== null && window.matchMedia(phone).matches) ref.current?.focus();
  }, [key]);
  return ref;
}

/* ───────────── Leads ───────────── */

export type SalesLeadListState =
  | { state: 'ready'; leads: readonly SalesLeadCard[]; nextCursor: string | null }
  | { state: 'loading' | 'unavailable' | 'denied' };
export type SalesLeadRecordState =
  | { state: 'ready'; detail: SalesLeadDetail; client?: SalesClient | null }
  | { state: 'loading' | 'unavailable' };

export type SalesLeadsProps = {
  title?: string;
  lead?: string;
  example?: boolean;
  access: SalesGrant;
  filter: SalesFilter;
  /** Host totals per filter; a missing one shows the label alone. */
  counts?: Partial<Record<SalesFilter, DeskCount>>;
  list: SalesLeadListState;
  selectedId?: string | null;
  record?: SalesLeadRecordState | null;
  text: SalesText;
  initialView?: 'list' | 'record';
  onFilter?: (filter: SalesFilter) => void;
  onSelect?: (id: string) => void;
  onMore?: () => void;
  onStatus?: (status: Exclude<SalesLeadStatus, 'converted'>) => void;
  onConvert?: () => void;
  onDraftReply?: () => void;
  /** Address supplied by Next host; a real destination must be a real href. */
  dealHref?: (dealId: string) => string;
  onOpenDeal?: (dealId: string) => void;
  onRetry?: () => void;
  chooseProjectHref?: string; onChooseProject?: () => void;
};

function leadMeta(lead: SalesLeadCard, text: SalesText) {
  return [statusLabel[lead.status], text.when(lead.receivedAt), lead.form || lead.source].filter(Boolean).join(' · ');
}

function LeadRecord({ props, headingRef, back }: {
  props: SalesLeadsProps; headingRef: Ref<HTMLHeadingElement>; back: ReactNode;
}) {
  const { record, access, text, onStatus, onConvert, onDraftReply, dealHref, onOpenDeal } = props;
  const id = useId();
  if (!record) {
    return (
      <section className="crm-sales-record crm-desk-idle" aria-labelledby={id}>
        <h2 id={id} ref={headingRef} tabIndex={-1} className="crm-desk-quiet">Lead</h2>
        <p className="crm-meta" data-provisional="copy">Choose a lead to see what they sent.</p>
      </section>
    );
  }
  if (record.state !== 'ready') {
    return (
      <section className="crm-sales-record" aria-labelledby={id}>
        {back}
        <h2 id={id} ref={headingRef} tabIndex={-1} className="crm-desk-quiet">
          {record.state === 'loading' ? 'Reading the lead' : 'The lead could not be read'}
        </h2>
      </section>
    );
  }
  const { detail, client } = record;
  const lead = detail.lead;
  const sent: (readonly [string, string])[] = [
    ['Received', [text.when(lead.receivedAt), lead.form || lead.source].filter(Boolean).join(' · ')],
  ];
  if (detail.message) sent.push(['Message', detail.message]);
  const kept = [lead.intakeEmail, detail.intakePhone, detail.intakeCompany].filter(Boolean).join(' · ');
  if (kept) sent.push(['Kept on the lead', kept]);
  const linked = lead.contactId !== null;
  const match = client?.match ?? null;
  const contactLine = linked
    ? 'Linked to a contact'
    : match ? `${match.name} · ${match.how}, not linked until you convert` : 'No match found. Find the person in People first.';
  const restrictions = client
    ? `${gateText('Outreach', client.outreach)} · ${gateText('Follow-up', client.followUp)}`
    : 'Restrictions not checked';
  const blocked = !client || client.outreach !== 'allowed' || client.followUp !== 'allowed';
  const converted = lead.status === 'converted';
  const canChange = access.change && !converted;
  const statuses = settable.filter(status => status !== lead.status);
  return (
    <section className="crm-sales-record" aria-labelledby={id}>
      {back}
      <h2 id={id} ref={headingRef} tabIndex={-1} className="crm-desk-name">{lead.name}</h2>
      <p className="crm-meta">{statusLabel[lead.status]}</p>
      <Block title="What they sent"><Fields facts={sent} /></Block>
      <Block title="Already a client?">
        <Fields facts={[[linked ? 'Contact' : 'Match by email', contactLine]]} />
        <p className="crm-desk-restrictions" data-blocked={blocked ? 'true' : undefined}>{restrictions}</p>
      </Block>
      {converted && lead.dealId && (dealHref
        ? <ButtonLink href={dealHref(lead.dealId)} prefetch={false} className="crm-desk-primary">Open the deal</ButtonLink>
        : onOpenDeal ? <Button type="button" className="crm-desk-primary" onClick={() => onOpenDeal(lead.dealId!)}>Open the deal</Button> : null)}
      {canChange && (
        <Block title="Lead actions">
          <div className="crm-desk-actions crm-sales-actions">
            {onDraftReply && client?.outreach === 'allowed' && (
              <Button type="button" variant="ghost" onClick={onDraftReply}>Draft reply</Button>
            )}
            {onStatus && statuses.map(status => (
              <Button key={status} type="button" variant="ghost" onClick={() => onStatus(status)}>{statusLabel[status]}</Button>
            ))}
            {onConvert && (linked || match) && (
              <Button type="button" className="crm-desk-primary" onClick={onConvert}>Convert…</Button>
            )}
          </div>
          <p className="crm-meta crm-desk-note">A status change is saved at the lead's revision and can be changed back. Nothing is sent.</p>
        </Block>
      )}
      {!access.change && <ReadOnly />}
    </section>
  );
}

export function SalesLeads(props: SalesLeadsProps) {
  const { title = 'Leads', lead = 'New inquiries · one card per person', example = false, filter, counts = {}, list,
    selectedId, text, initialView = 'list', onFilter, onSelect, onMore } = props;
  const [view, setView] = useState(initialView);
  const listHeading = useFocusOnChange(view === 'list' ? 'list' : null);
  const recordHeading = useFocusOnChange(view === 'record' ? `record-${selectedId}` : null);
  const id = useId();
  const count = counts[filter];
  const heading = count ? `${filterLabel(filter)} · ${deskCountText(count)}` : filterLabel(filter);
  return (
    <div className="crm-sales-page" data-view={list.state === 'ready' ? view : 'list'}>
      <Head title={title} lead={lead} example={example} headingRef={listHeading} />
      {list.state !== 'ready' ? <Unread state={list.state} what="leads" onRetry={props.onRetry} onChooseProject={props.onChooseProject} chooseProjectHref={props.chooseProjectHref} /> : (
        <div className="crm-sales-split" data-view={view}>
          <nav className="crm-desk-counters crm-sales-filters" aria-label="Lead status">
            {filters.map(key => {
              const value = counts[key];
              return (
                <Button variant="ghost" key={key} type="button" className="crm-desk-counter" aria-pressed={key === filter} data-filter={key}
                  data-state={value?.state ?? 'unknown'} onClick={() => { onFilter?.(key); setView('list'); }}>
                  {value && <span className="crm-desk-count">{deskCountText(value)}</span>}
                  <span>{filterLabel(key)}</span>
                </Button>
              );
            })}
          </nav>
          <section className="crm-sales-list" aria-labelledby={id}>
            <h2 id={id}>{heading}</h2>
            {list.leads.length === 0 ? (
              <p className="crm-meta" data-provisional="copy">No leads here.</p>
            ) : (
              <ul className="crm-desk-rows" aria-labelledby={id}>
                {list.leads.map(item => (
                  <li key={item.id}>
                    <Button variant="ghost" type="button" className="crm-desk-row" data-item={item.id}
                      aria-current={item.id === selectedId ? 'true' : undefined}
                      onClick={() => { onSelect?.(item.id); setView('record'); }}>
                      <strong>{item.name}</strong>
                      <span className="crm-meta">{leadMeta(item, text)}</span>
                    </Button>
                  </li>
                ))}
              </ul>
            )}
            {list.nextCursor && onMore && <Button type="button" variant="outline" onClick={onMore}>Show more</Button>}
          </section>
          <LeadRecord props={props} headingRef={recordHeading}
            back={<BackButton phoneOnly label={`Back to ${filterLabel(filter)}`} onClick={() => setView('list')} />} />
        </div>
      )}
    </div>
  );
}

/* ───────────── Convert ───────────── */

export type SalesConvertState = { state: 'edit' | 'pending' } | { state: 'failed'; message: string };

export type SalesConvertProps = {
  leadName: string;
  example?: boolean;
  /** The contact to link: linked already, or the proposed match the advisor confirms here. */
  contact: Readonly<{ id: string; name: string; how: string }>;
  /** Intake fields that stay the lead's evidence. */
  kept: readonly string[];
  pipelines: readonly { key: string; name: string }[];
  pipeline: string;
  /** The first stage of the chosen pipeline, from configuration. */
  firstStage: string;
  followUp: string;
  evidence: string;
  state: SalesConvertState;
  onPipeline?: (key: string) => void;
  onEvidence?: (evidence: string) => void;
  onConvert?: (plan: { contactId: string; pipeline: string; evidence: string }) => void;
  onBack?: () => void;
};

export function SalesConvert(props: SalesConvertProps) {
  const { leadName, example, contact, kept, pipelines, pipeline, firstStage, followUp, evidence, state,
    onPipeline, onEvidence, onConvert, onBack } = props;
  const evidenceId = useId();
  const blank = evidence.trim() === '';
  return (
    <div className="crm-sales-page">
      <Head title={`Convert ${leadName}'s lead`} lead="Check the plan; nothing is written until you confirm." example={example}
        back={<BackButton label="Back to the lead" onClick={onBack} />} />
      <div className="crm-sales-columns">
        <div className="crm-sales-stack">
          <Block title="Contact"><Fields facts={[['Link', `${contact.name} · ${contact.how}`]]} /></Block>
          <Block title="Kept on the lead">
            <Fields facts={[[kept.length ? kept.join(', ') : 'Nothing else', 'Stay the lead\'s evidence; they never edit the contact.']]} />
          </Block>
        </div>
        <div className="crm-sales-stack">
          <Block title="Opportunity">
            <div className="crm-directory-kinds crm-sales-choices" role="group" aria-label="Pipeline">
              {pipelines.map(item => (
                <Button key={item.key} type="button" variant="ghost" aria-pressed={item.key === pipeline}
                  onClick={() => onPipeline?.(item.key)}>{item.name}</Button>
              ))}
            </div>
            <Fields facts={[['Stage', `${firstStage} (first stage, from configuration)`], ['Next follow-up', followUp]]} />
            <label className="crm-sales-label" htmlFor={evidenceId}>Stage evidence</label>
            <textarea id={evidenceId} className="crm-sales-input" rows={2} value={evidence} required
              onChange={event => onEvidence?.(event.target.value)} />
            {state.state === 'failed' && <p className="crm-desk-notice" role="alert">{state.message}</p>}
            {onConvert && (
              <Button type="button" className="crm-desk-primary" disabled={blank || state.state === 'pending'}
                onClick={() => onConvert({ contactId: contact.id, pipeline, evidence: evidence.trim() })}>
                {state.state === 'pending' ? 'Converting…' : 'Convert lead'}
              </Button>
            )}
          </Block>
          <p className="crm-meta crm-desk-note">The same submission sent twice makes no second deal.</p>
        </div>
      </div>
    </div>
  );
}

/* ───────────── Pipeline ───────────── */

export type SalesBoardState = { state: 'ready'; board: SalesBoard } | { state: 'loading' | 'unavailable' | 'denied' };

export type SalesPipelineProps = {
  example?: boolean;
  access: SalesGrant;
  board: SalesBoardState;
  text: SalesText;
  /** The weighted estimate, when the profile configures band midpoints; otherwise said so. */
  forecast?: string | null;
  /** Host extras on a card, e.g. a lead score with its source. */
  extra?: (deal: SalesDealCard) => string | null;
  onPipeline?: (key: string) => void;
  /** Address supplied by Next host, never reconstructed here. */
  dealHref?: (id: string) => string;
  onOpenDeal?: (id: string) => void;
  onMove?: (id: string) => void;
  onRetry?: () => void;
  chooseProjectHref?: string; onChooseProject?: () => void;
};

export function salesDealLine(deal: SalesDealCard, stage: SalesStage | undefined, text: SalesText, extra?: string | null) {
  const final = stage && stage.outcome !== 'open';
  return [deal.budgetBand || null, final ? 'Final stage' : `follow-up ${text.day(deal.nextFollowUpOn)}`, extra ?? null]
    .filter(Boolean).join(' · ');
}

export function SalesPipeline(props: SalesPipelineProps) {
  const { example, access, board, text, forecast, extra, onPipeline, onOpenDeal, onMove } = props;
  const id = useId();
  if (board.state !== 'ready') {
    return (
      <div className="crm-sales-page">
        <Head title="Pipeline" lead="Open stages" example={example} />
        <Unread state={board.state} what="the pipeline" onRetry={props.onRetry} onChooseProject={props.onChooseProject} chooseProjectHref={props.chooseProjectHref} />
      </div>
    );
  }
  const { pipelines, stages } = board.board;
  const current = pipelines.find(item => item.key === board.board.pipeline);
  if (!current) {
    return (
      <div className="crm-sales-page">
        <Head title="Pipeline" lead="No pipeline is configured for this project." example={example} />
      </div>
    );
  }
  const open = stages.filter(stage => stage.outcome === 'open');
  const total = stages.reduce((sum, stage) => sum + stage.count, 0);
  const openCount = open.reduce((sum, stage) => sum + stage.count, 0);
  const budget = open.reduce((sum, stage) => sum + stage.withBudget, 0);
  return (
    <div className="crm-sales-page">
      <Head title="Pipeline" lead={`Open stages · ${current.name}`} example={example} />
      <div className="crm-sales-stack">
        <nav className="crm-desk-counters crm-sales-pipelines" aria-label="Pipeline">
          {pipelines.map(item => (
            <Button variant="ghost" key={item.key} type="button" className="crm-desk-counter" aria-pressed={item.key === current.key}
              data-pipeline={item.key} disabled={!onPipeline}
              onClick={() => onPipeline?.(item.key)}>
              {/* Only the pipeline on screen has counts: the board reads one pipeline at a time. */}
              {item.key === current.key && <span className="crm-desk-count">{total}</span>}
              <span>{item.name}</span>
            </Button>
          ))}
        </nav>
        <Block title={`Forecast · ${current.name}`}>
          <Fields facts={[
            ['Open', `${openCount} ${openCount === 1 ? 'opportunity' : 'opportunities'} · ${budget} with a budget band`],
            ['Weighted estimate', forecast ?? 'Not computed: band midpoints are not configured for this project.'],
          ]} />
        </Block>
        <section className="crm-desk-block crm-sales-block" aria-labelledby={id}>
          <h2 id={id}>Board by stage</h2>
          <div className="crm-sales-board">
            {stages.map(stage => (
              <section key={stage.key} className="crm-sales-stage" aria-label={`${stage.name} · ${stage.count}`} data-stage={stage.key}>
                <h3>{stage.name} · {stage.count}</h3>
                <ul>
                  {stage.deals.map(deal => (
                    <li key={deal.id} className="crm-sales-card">
                      {props.dealHref ? <ButtonLink href={props.dealHref(deal.id)} prefetch={false} variant="ghost" className="crm-sales-card-open">
                        <strong>{deal.name}</strong>
                        <span className="crm-meta">{salesDealLine(deal, stage, text, extra?.(deal))}</span>
                      </ButtonLink> : onOpenDeal ? <Button variant="ghost" type="button" className="crm-sales-card-open" onClick={() => onOpenDeal(deal.id)}>
                        <strong>{deal.name}</strong>
                        <span className="crm-meta">{salesDealLine(deal, stage, text, extra?.(deal))}</span>
                      </Button> : <div className="crm-sales-card-open" aria-label={deal.name}>
                        <strong>{deal.name}</strong>
                        <span className="crm-meta">{salesDealLine(deal, stage, text, extra?.(deal))}</span>
                      </div>}
                      {access.change && onMove && (
                        <Button type="button" variant="ghost" className="crm-sales-card-move" aria-label={`Move ${deal.name}`}
                          onClick={() => onMove(deal.id)}>Move…</Button>
                      )}
                    </li>
                  ))}
                </ul>
                {stage.truncated && (
                  <p className="crm-meta" data-provisional="copy">Showing {stage.deals.length} of {stage.count}.</p>
                )}
              </section>
            ))}
          </div>
        </section>
        <p className="crm-meta crm-desk-note">
          {access.change ? 'Pick Move on a card to change its stage. Final stages ask again.' : 'You can read the pipeline. Moving needs the sales change grant.'}
        </p>
      </div>
    </div>
  );
}

/* ───────────── Stage move ───────────── */

export type SalesMoveState =
  | { state: 'edit' | 'pending' }
  /** The deal changed since it was read: nothing was written. */
  | { state: 'stale'; changes: readonly (readonly [string, string])[] };

export type SalesStageMoveProps = {
  access: SalesGrant;
  deal: SalesDealCard;
  stages: readonly Pick<SalesStage, 'key' | 'name' | 'outcome'>[];
  to: string;
  evidence: string;
  state: SalesMoveState;
  /** The board around the deal, shown beside the sheet at 1440. */
  nearby?: Readonly<{ title: string; rows: readonly { id: string; name: string; meta: string }[] }>;
  onTo?: (key: string) => void;
  onEvidence?: (evidence: string) => void;
  onMove?: (move: { stage: string; evidence: string; confirmFinal: boolean }) => void;
  onReview?: () => void;
  onCancel?: () => void;
};

export function SalesStageMove(props: SalesStageMoveProps) {
  const { access, deal, stages, to, evidence, state, nearby, onTo, onEvidence, onMove, onReview, onCancel } = props;
  const evidenceId = useId();
  const nearbyId = useId();
  const toId = useId();
  const from = stages.find(stage => stage.key === deal.stage);
  const target = stages.find(stage => stage.key === to);
  const final = target !== undefined && target.outcome !== 'open';
  const blank = evidence.trim() === '';
  const title = state.state === 'stale'
    ? 'Not moved: the deal changed'
    : final ? `Set ${deal.name} to ${target!.name}?` : `Move ${deal.name}`;
  let body: ReactNode;
  if (state.state === 'stale') {
    body = (
      <>
        <Block title="What changed"><Fields facts={state.changes} /></Block>
        <Block title="Nothing was written">
          <p className="crm-meta">Your move and its evidence were not saved. Review the deal, then move it again.</p>
          {onReview && <Button type="button" className="crm-desk-primary" onClick={onReview}>Review the deal</Button>}
        </Block>
      </>
    );
  } else {
    const canFinal = !final || access.final;
    body = (
      <>
        <Block title={final ? 'Final stage' : 'The move'}>
          <Fields facts={[['From', from?.name ?? deal.stage], ['Revision', `${deal.version}, checked when you save`]]} />
          <p className="crm-sales-label" id={toId}>To</p>
          <div className="crm-directory-kinds crm-sales-choices" role="group" aria-labelledby={toId}>
            {stages.filter(stage => stage.key !== deal.stage).map(stage => (
              <Button key={stage.key} type="button" variant="ghost" aria-pressed={stage.key === to} onClick={() => onTo?.(stage.key)}>
                {stage.name}
              </Button>
            ))}
          </div>
          {final && (
            <p className="crm-desk-restrictions" data-blocked="true">
              {canFinal
                ? `${target!.name} ends the deal as ${target!.outcome}. It stays in the history and can be undone.`
                : `${target!.name} is a final stage. Setting it needs the final-stage grant.`}
            </p>
          )}
        </Block>
        {canFinal && (
          <Block title="Evidence">
            <label className="crm-sales-label" htmlFor={evidenceId}>Evidence</label>
            <textarea id={evidenceId} className="crm-sales-input" rows={2} value={evidence} required
              placeholder="What was written or said, and when" onChange={event => onEvidence?.(event.target.value)} />
            {!final && (
              <Fields facts={[['History', 'Saved with the move in the stage history'], ['Undo', 'A reverse move with its own history row']]} />
            )}
            {onMove && target && (
              <Button type="button" className="crm-desk-primary" disabled={blank || state.state === 'pending'}
                onClick={() => onMove({ stage: target.key, evidence: evidence.trim(), confirmFinal: final })}>
                {state.state === 'pending' ? 'Saving…' : final ? `Yes, set ${target.name}` : 'Move'}
              </Button>
            )}
          </Block>
        )}
        <p className="crm-meta crm-desk-note">One line of evidence is required. Nothing is sent.</p>
      </>
    );
  }
  return (
    <div className="crm-sales-page">
      <div className="crm-sales-move">
        {nearby && (
          <section className="crm-sales-nearby" aria-labelledby={nearbyId}>
            <h2 id={nearbyId}>{nearby.title}</h2>
            <ul className="crm-desk-rows">
              {nearby.rows.map(row => (
                <li key={row.id}>
                  <div className="crm-desk-row" aria-current={row.id === deal.id ? 'true' : undefined}>
                    <strong>{row.name}</strong><span className="crm-meta">{row.meta}</span>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        )}
        <div className="crm-sales-stack crm-sales-sheet">
          <Head title={title} lead={state.state === 'stale' ? deal.name : `${from?.name ?? deal.stage} → ${target?.name ?? 'choose a stage'}`}
            back={<BackButton label="Back to Pipeline" onClick={onCancel} />} />
          {body}
        </div>
      </div>
    </div>
  );
}

/* ───────────── Deal ───────────── */

const roleLabel = (role: string) => `${role.charAt(0).toUpperCase()}${role.slice(1).replace(/_/g, ' ')}`;

export type SalesDealState = { state: 'ready'; detail: SalesDealDetail } | { state: 'loading' | 'unavailable' | 'denied' };

export type SalesDealProps = {
  example?: boolean;
  access: SalesGrant;
  deal: SalesDealState;
  pipelineName: string;
  stages: readonly Pick<SalesStage, 'key' | 'name' | 'outcome'>[];
  client?: SalesClient | null;
  text: SalesText;
  /** Phone sections start closed; at 1440 every section is open. */
  initialOpen?: boolean;
  backHref?: string;
  onBack?: () => void;
  onFollowUp?: () => void;
  onMove?: () => void;
  onUndo?: (changeId: number) => void;
  onRetry?: () => void;
  chooseProjectHref?: string; onChooseProject?: () => void;
};

function Section({ title, summary, open, children }: { title: string; summary: string; open: boolean; children: ReactNode }) {
  return (
    <details className="crm-desk-block crm-sales-block crm-sales-section" open={open || undefined}>
      <summary><h2>{title}</h2><span className="crm-meta">{summary}</span></summary>
      {children}
    </details>
  );
}

export function SalesDeal(props: SalesDealProps) {
  const { example, access, deal, pipelineName, stages, client, text, backHref, onBack, onFollowUp, onMove, onUndo } = props;
  const [open] = useState(() => props.initialOpen ?? !(typeof window !== 'undefined' && window.matchMedia(phone).matches));
  if (deal.state !== 'ready') {
    return (
      <div className="crm-sales-page">
        <Head title="Deal" lead={pipelineName} example={example} back={<BackButton label="Back to Pipeline" href={backHref} onClick={onBack} />} />
        <Unread state={deal.state} what="the deal" onRetry={props.onRetry} onChooseProject={props.onChooseProject} chooseProjectHref={props.chooseProjectHref} />
      </div>
    );
  }
  const d = deal.detail;
  const name = (key: string | null) => (key === null ? 'Start' : stages.find(stage => stage.key === key)?.name ?? key);
  const reversed = new Set(d.history.map(event => event.reverses).filter((value): value is number => value !== null));
  const newest = d.history[0];
  const undoable = newest && newest.reverses === null && !reversed.has(newest.id) && newest.fromStage !== null;
  const details: (readonly [string, string])[] = [
    ['Next follow-up', text.day(d.deal.nextFollowUpOn)],
    ['Closing date', text.day(d.closingOn)],
    ['On hold until', text.day(d.onHoldUntil)],
    ['Budget band', d.deal.budgetBand || 'Not set'],
    ['Product', d.product.length ? d.product.join(', ') : 'Not set'],
    ['Area', d.area || 'Not set'],
    ['Next step', d.nextStep || 'Not set'],
  ];
  if (d.deal.closeProbability !== null) {
    details.push(['Close probability', `${d.deal.closeProbability}%${d.probabilityReason ? ` · ${d.probabilityReason}` : ''}`]);
  }
  const clientFacts: (readonly [string, string])[] = client ? [
    ['Restrictions', `${gateText('Outreach', client.outreach)} · ${gateText('Follow-up', client.followUp)}`],
    ...(client.score ? [['Score', client.score] as const] : []),
    ...(client.summary ? [['Summary', client.summary] as const] : []),
  ] : [['Restrictions', 'Not checked']];
  const moves = d.history.length;
  return (
    <div className="crm-sales-page">
      <Head title={d.deal.name} lead={`${pipelineName} · ${name(d.deal.stage)} · revision ${d.deal.version}`} example={example}
        back={<BackButton label="Back to Pipeline" href={backHref} onClick={onBack} />} />
      <div className="crm-sales-columns">
        <div className="crm-sales-stack">
          <Block title="Client"><Fields facts={clientFacts} /></Block>
          <Block title="People by role">
            {d.participants.length
              ? <Fields facts={d.participants.map(person => [person.name, roleLabel(person.role)] as const)} />
              : <p className="crm-meta">No people are linked yet.</p>}
          </Block>
        </div>
        <div className="crm-sales-stack">
          <Section title="Stage history" summary={`${moves} ${moves === 1 ? 'move' : 'moves'} with evidence`} open={open}>
            <ol className="crm-sales-history">
              {d.history.map(event => (
                <li key={event.id}>
                  <strong>{name(event.toStage)} · {text.when(event.at)}{event.reverses !== null ? ' · undo' : ''}</strong>
                  <span className="crm-meta">“{event.evidence}”</span>
                </li>
              ))}
            </ol>
            {access.change && undoable && onUndo && (
              <Button type="button" variant="ghost" className="crm-sales-undo" onClick={() => onUndo(newest.id)}>
                Undo the move to {name(newest.toStage)}
              </Button>
            )}
          </Section>
          <Section title="Details" summary={`Next follow-up ${text.day(d.deal.nextFollowUpOn)}`} open={open}>
            <Fields facts={details} />
          </Section>
          {access.change && (
            <div className="crm-desk-actions">
              {onFollowUp && <Button type="button" className="crm-desk-primary" onClick={onFollowUp}>Set next follow-up</Button>}
              {onMove && <Button type="button" variant="ghost" onClick={onMove}>Move stage…</Button>}
            </div>
          )}
          <p className="crm-meta crm-desk-note">
            {access.change ? 'Each change is a command at the deal\'s revision, with a history row.' : 'You can read this deal. Changes need the sales change grant.'}
          </p>
        </div>
      </div>
    </div>
  );
}

/* ───────────── The desk's Deal tab ───────────── */

export type SalesDealTabProps = {
  deal: SalesDealCard;
  pipelineName: string;
  stageName: string;
  text: SalesText;
  /** The newest stage change, as host text. */
  lastMove?: string | null;
  onOpenDeal?: (id: string) => void;
};

/** Content for `ObligationDesk`'s Deal tab: the deal at a glance, and the way to the record. */
export function SalesDealTab({ deal, pipelineName, stageName, text, lastMove, onOpenDeal }: SalesDealTabProps) {
  return (
    <>
      <article>
        <h3>{deal.name}</h3>
        <p>{pipelineName} · {stageName} · next follow-up {text.day(deal.nextFollowUpOn)}</p>
      </article>
      {deal.budgetBand && <article><h3>Budget band</h3><p>{deal.budgetBand}</p></article>}
      {lastMove && <article><h3>Last stage change</h3><p>{lastMove}</p></article>}
      {onOpenDeal && <Button type="button" variant="ghost" className="crm-sales-open" onClick={() => onOpenDeal(deal.id)}>Open the deal</Button>}
    </>
  );
}
