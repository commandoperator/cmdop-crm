import { useId, useState } from 'react';
import { Button, CopyButton, Label, PopupSelect, RadioGroup, RadioGroupItem, Textarea } from '@djangocfg/ui-core/components';
import { LineButton, LinkButton, MoreButton, RowButton } from './controls';
import { Monogram, V2Shell, initialsOf, useV2Labels, type V2PhoneView, PhoneBack } from './shell';
import { ToolbarTitle } from '@djangocfg/ui-core/components';
import { Notes, type NotesState } from './notes';

// CRM V2 Leads: inquiries from the site forms in the list, the inquiry with what the person wrote in the detail.
// Status changes are writes the host offers only when they are
// released. Add to CRM shows its plan in the inquiry and calls `onConvert` only on the operator's
// confirm; without `onConvert` the inquiry stays read only.

// Lead statuses are consumer data: the host may pass its own list;
// these are the core defaults, matching the Django lead statuses.
/** A status key from the host's list. */
export type LeadStatus = string;
/** `all` or a filterable status key. */
export type LeadFilter = string;
export type LeadStatusTone = 'new' | 'done' | 'wait' | 'stop';
export type LeadStatusOption = Readonly<{ key: string; label: string; tone?: LeadStatusTone; filterable?: boolean }>;

export const defaultLeadStatuses: readonly LeadStatusOption[] = [
  { key: 'new', label: 'New', tone: 'new', filterable: true },
  { key: 'contacted', label: 'Contacted', filterable: true },
  { key: 'qualified', label: 'Qualified', tone: 'done', filterable: true },
  { key: 'not_now', label: 'Not now', filterable: true },
  { key: 'spam', label: 'Spam', tone: 'stop', filterable: true },
  { key: 'converted', label: 'Converted', tone: 'done' },
];
export const leadStatusLabel: Readonly<Record<string, string>> =
  Object.fromEntries(defaultLeadStatuses.map((status) => [status.key, status.label]));

function statusOf(statuses: readonly LeadStatusOption[], key: string): LeadStatusOption {
  return statuses.find((status) => status.key === key) ?? { key, label: key };
}

export type LeadRow = Readonly<{
  id: string;
  name: string;
  status: LeadStatus;
  /** Host text: the time today, the date otherwise. */
  time: string;
  /** Host text, e.g. "Website · Contact form". */
  source: string;
  /**
   * Who sent it, as the host matches people (e.g. the lower-cased intake address). Rows with the same key fold under the
   * newest (one card per person). Absent: the row stands alone.
   */
  personKey?: string;
}>;

/** One card per person: each key's newest row (the list is newest first) with its earlier rows in list order. */
export function foldLeads(rows: readonly LeadRow[]): { row: LeadRow; earlier: LeadRow[] }[] {
  const folds: { row: LeadRow; earlier: LeadRow[] }[] = [];
  const byKey = new Map<string, { row: LeadRow; earlier: LeadRow[] }>();
  for (const row of rows) {
    const fold = row.personKey ? byKey.get(row.personKey) : undefined;
    if (fold) { fold.earlier.push(row); continue; }
    const next = { row, earlier: [] as LeadRow[] };
    folds.push(next);
    if (row.personKey) byKey.set(row.personKey, next);
  }
  return folds;
}

export type LeadListState =
  | { state: 'ready'; rows: readonly LeadRow[]; hasMore?: boolean }
  | { state: 'loading' | 'unavailable' | 'denied' };

export type LeadDetail = Readonly<{
  id: string;
  name: string;
  status: LeadStatus;
  /** Host text of the arrival, e.g. "15 Dec, 10:24 · Website · Contact form". */
  received: string;
  facts: readonly { label: string; value: string }[];
  /** What the person wrote, plain text. */
  message: string;
  /** Where the person wants the answer, host text: "Telegram · @sofia". */
  wants?: string;
  /** The person asked not to be contacted: said first, and the host passes no reply and no prepared answer. */
  doNotContact?: boolean;
  /** Links that open the reader's own mail program or messenger, the wanted channel first. The CRM sends nothing. */
  reply?: readonly Readonly<{ label: string; href: string }>[];
  /** An answer prepared elsewhere: the reader copies it or a reply link carries it. The CRM sends nothing. */
  prepared?: Readonly<{ subject: string; text: string; /** Who or what wrote it and when, host text. */ by: string }>;
  /** Set when the inquiry is linked to a person or a deal. */
  contactId?: string | null;
  dealId?: string | null;
  /** Set while the engine holds the inquiry for review; absent once released. */
  held?: LeadHeld;
}>;

/** One side-by-side line of a possible duplicate: a field, what the inquiry says, what the known client has. */
export type HeldCompare = Readonly<{ label: string; inquiry: string; known: string }>;

/**
 * Why the engine held an inquiry, with what the reviewer needs to decide. It never matches by name: a phone
 * known under another address is a possible duplicate, several clients with the address are several matches.
 */
export type LeadHeld =
  | Readonly<{ reason: 'unknown_source'; sources: readonly Readonly<{ key: string; name: string }>[];
      /** The engine's best guess of the source and why, e.g. "the ad's reply address". */
      guess?: Readonly<{ key: string; why: string }> }>
  | Readonly<{ reason: 'possible_duplicate'; candidate: Readonly<{ id: string; name: string; how: string }>; compare: readonly HeldCompare[] }>
  | Readonly<{ reason: 'several_matches'; candidates: readonly Readonly<{ id: string; name: string; how: string }>[] }>
  | Readonly<{ reason: 'no_contact_details' }>;

/**
 * The reviewer's decision on a held inquiry: its source, who it is (`contact: null`: a new person), or not a lead.
 * Releasing it opens the usual Add to CRM plan with that person; nothing is written until then.
 */
export type HeldDecision =
  | Readonly<{ kind: 'source'; source: string }>
  | Readonly<{ kind: 'contact'; contact: string | null }>
  | Readonly<{ kind: 'not_a_lead' }>;

export type LeadDetailState =
  | { state: 'ready'; lead: LeadDetail }
  | { state: 'empty' | 'loading' | 'unavailable' | 'denied' };

/**
 * What Add to CRM would do for one inquiry, from the host: a client found by the inquiry's address (a proposal the
 * operator accepts, never linked on their behalf), that person's open opportunity, the pipelines a new one may start in
 * with their first stage, the follow-up date and a suggested evidence line citing the inquiry.
 */
export type LeadConvertPlan = Readonly<{
  /** The existing client with the inquiry's address; absent: a new contact is the only choice. */
  match?: Readonly<{ id: string; name: string; how: string }> | null;
  /** The address belongs to the match, so a second contact with it is not offered. */
  matchOnly?: boolean;
  /** The person's open opportunity; only offered with the matched client. */
  openDeal?: Readonly<{ id: string; name: string; stage: string }> | null;
  pipelines: readonly Readonly<{ key: string; name: string; firstStage: string }>[];
  /** Host text, e.g. "18 Dec (three days after the inquiry)". */
  followUp: string;
  /** Suggested stage evidence, e.g. "Inquiry of 15 Dec through the contact form"; the operator can change it. */
  evidence: string;
}>;

/** The operator's confirmed plan. `contact: null` creates a lead contact; `deal.link` links an open opportunity. */
export type LeadConvert = Readonly<{
  contact: string | null;
  deal: Readonly<{ link: string }> | Readonly<{ pipeline: string }>;
  evidence: string;
}>;

export type LeadConvertState = { state: 'pending' } | { state: 'failed'; message: string };

/** Pipeline and Leads are two views of Sales; the host routes between them. */
export type SalesView = 'pipeline' | 'leads';

export type LeadsDeskProps = {
  filter: LeadFilter;
  list: LeadListState;
  selectedId?: string | null;
  detail: LeadDetailState;
  phoneView?: V2PhoneView;
  onFilter?: (filter: LeadFilter) => void;
  onSelect?: (id: string) => void;
  onBack?: () => void;
  onMore?: () => void;
  onOpenPerson?: (id: string) => void;
  onOpenDeal?: (id: string) => void;
  /** The consumer's lead statuses; default `defaultLeadStatuses`. */
  statuses?: readonly LeadStatusOption[];
  /** Add to CRM for the selected inquiry. Offered only with `onConvert`, for an inquiry with no deal yet. */
  convertPlan?: LeadConvertPlan;
  convert?: LeadConvertState;
  onConvert?: (convert: LeadConvert) => void;
  /** Decide on a held inquiry. Without it a held inquiry says why it is held and offers nothing. */
  onRelease?: (decision: HeldDecision) => void;
  release?: LeadConvertState;
  /** A person's word about the selected inquiry: answered, not a fit or spam. Absent: the viewer may not mark. */
  onMark?: (mark: LeadMark) => void;
  mark?: LeadConvertState;
  /** Notes beside the selected inquiry; absent: none to show. */
  notes?: NotesState;
  /** The last saved mark, over the list, with its Undo. `label` is the status word. */
  marked?: Readonly<{ name: string; label: string; onUndo?: () => void; undoing?: boolean }>;
};

/** Core lead statuses a person sets by hand. "Answered" is their statement, never proof of a mail. */
export type LeadMark = 'new' | 'contacted' | 'not_now' | 'spam';
const leadMarks: readonly (readonly [LeadMark, string])[] = [['contacted', 'Answered'], ['not_now', 'Not a fit'], ['spam', 'Spam']];

const closedStatuses = new Set(['converted', 'spam']);


/** "3 deals" in the profile's words: `terms` are the page labels' `deal` and `deals`, lower-cased here. */
export function dealCountText(count: number, terms: Readonly<{ deal: string; deals: string }> = { deal: 'Deal', deals: 'Deals' }): string {
  return `${count} ${(count === 1 ? terms.deal : terms.deals).toLowerCase()}`;
}

export function LeadsDesk(props: LeadsDeskProps) {
  const labels = useV2Labels();
  const { list, selectedId = null, detail, phoneView = 'list', filter } = props;
  const statuses = props.statuses ?? defaultLeadStatuses;
  const filterLabel = (key: LeadFilter) => (key === 'all' ? 'All' : statusOf(statuses, key).label);
  const filters: readonly LeadFilter[] = ['all', ...statuses.filter((status) => status.filterable).map((status) => status.key)];
  const folds = list.state === 'ready' ? foldLeads(list.rows) : [];
  const selectedFold = folds.find((fold) => fold.row.id === selectedId || fold.earlier.some((row) => row.id === selectedId));
  const others = selectedFold ? [selectedFold.row, ...selectedFold.earlier].filter((row) => row.id !== selectedId) : [];
  return (
    <V2Shell
      layout="records"
      phoneView={phoneView}
    >
      <section className="v2-list v2-pane" aria-label={labels.terms.leads}>
        <header className="v2-list-head v2-records-head">
          <PhoneBack onBack={props.onBack} label={labels.menu} />
          <ToolbarTitle title={labels.terms.leads} />
          {/* macOS popup button (ui-core 2.1.738): grey "Show" label, native menu, double chevron. */}
          <PopupSelect label="Show" value={filter} onValueChange={(value) => props.onFilter?.(value)} disabled={!props.onFilter}
            options={filters.map((item) => ({ value: item, label: filterLabel(item) }))} />
        </header>
        {props.marked ? (
          <div className="v2-undo" role="status">
            <span>{props.marked.name}: {props.marked.label}</span>
            {props.marked.onUndo ? <Button variant="outline" size="sm" disabled={props.marked.undoing} onClick={props.marked.onUndo}>Undo</Button> : null}
          </div>
        ) : null}
        {list.state === 'ready' ? (
          list.rows.length === 0 ? (
            <p className="v2-list-note" role="status">
              {filter === 'all' ? 'No inquiries yet.' : `No ${filterLabel(filter).toLowerCase()} inquiries.`}
            </p>
          ) : (
            <div className="v2-rows v2-pane-scroll">
              <ul>
                {folds.map(({ row, earlier }) => (
                  <li key={row.id}>
                    <RowButton selected={row === selectedFold?.row} onClick={() => props.onSelect?.(row.id)}>
                      <span className="v2-row-top">
                        <strong>{row.name}</strong>
                        <time>{row.time}</time>
                      </span>
                      <span className="v2-row-subject">{row.source}</span>
                      {earlier.length > 0 ? <span className="v2-row-preview">+{earlier.length} earlier {earlier.length === 1 ? 'inquiry' : 'inquiries'}</span> : null}
                      <span className="v2-status v2-row-status">
                        <span aria-hidden className="v2-dot" data-tone={statusOf(statuses, row.status).tone} />
                        {statusOf(statuses, row.status).label}
                      </span>
                    </RowButton>
                  </li>
                ))}
              </ul>
              {list.hasMore && props.onMore ? (
                <MoreButton onClick={props.onMore} />
              ) : null}
            </div>
          )
        ) : (
          <p className="v2-list-note" role="status">
            {{ loading: 'Loading inquiries…', unavailable: 'Leads are unavailable right now.', denied: 'You do not have access to Leads.' }[list.state]}
          </p>
        )}
      </section>

      <article className="v2-reader" aria-label="Inquiry">
        <div className="v2-toolbar v2-toolbar-plain">
          <PhoneBack onBack={props.onBack} label={labels.terms.leads} />
        </div>
        {detail.state === 'ready' ? <LeadPage {...props} lead={detail.lead} others={others} /> : (
          <p className="v2-reader-note" role="status">
            {{ empty: 'No inquiry selected', loading: 'Loading…', unavailable: 'This inquiry cannot be read right now.', denied: 'You do not have access to this inquiry.' }[detail.state]}
          </p>
        )}
      </article>
    </V2Shell>
  );
}

const heldWhy: Record<LeadHeld['reason'], string> = {
  unknown_source: 'It came from a source we do not know.',
  possible_duplicate: 'Its phone belongs to a client we know under another address.',
  several_matches: 'Its address belongs to more than one client.',
  no_contact_details: 'It has no email address or phone to answer.',
};

/** Why the engine held the inquiry, and the one decision that releases it. */
function HeldReview({ held, release, onRelease }: { held: LeadHeld; release?: LeadConvertState; onRelease?: (decision: HeldDecision) => void }) {
  const labels = useV2Labels();
  const ids = { title: useId(), choice: useId() };
  // The engine's guess is preselected; a client among several matches never is.
  const [choice, setChoice] = useState(held.reason === 'unknown_source' ? held.guess?.key ?? '' : '');
  const pending = release?.state === 'pending';
  const notLead = onRelease ? <Button variant="ghost" disabled={pending} onClick={() => onRelease({ kind: 'not_a_lead' })}>Not a lead</Button> : null;
  return (
    <section className="v2-block v2-move" aria-labelledby={ids.title}>
      <h3 id={ids.title}>{labels.queues.held}</h3>
      <p className="m-0">{heldWhy[held.reason]}</p>
      {held.reason === 'unknown_source' ? (
        <>
          {held.guess ? <p className="v2-quiet">Best guess: {held.sources.find((source) => source.key === held.guess!.key)?.name ?? held.guess.key} ({held.guess.why}).</p> : null}
          {onRelease ? (
            <RadioGroup value={choice} onValueChange={setChoice} aria-label="Source" disabled={pending}>
              {held.sources.map((source) => (
                <div key={source.key} className="v2-move-stage">
                  <RadioGroupItem id={`${ids.choice}-${source.key}`} value={source.key} />
                  <Label htmlFor={`${ids.choice}-${source.key}`}>{source.name}</Label>
                </div>
              ))}
            </RadioGroup>
          ) : null}
          {onRelease ? (
            <div className="v2-move-actions">
              <Button disabled={!choice || pending} onClick={() => onRelease({ kind: 'source', source: choice })}>
                {pending ? 'Saving…' : `Accept as ${held.sources.find((source) => source.key === choice)?.name ?? 'this source'}`}
              </Button>
              {notLead}
            </div>
          ) : null}
        </>
      ) : null}
      {held.reason === 'possible_duplicate' ? (
        <>
          <table className="v2-compare">
            <caption className="sr-only">This inquiry beside {held.candidate.name}</caption>
            <thead><tr><th scope="col">Field</th><th scope="col">This inquiry</th><th scope="col">{held.candidate.name}</th></tr></thead>
            <tbody>
              {held.compare.map((line) => (
                <tr key={line.label} data-same={line.inquiry === line.known || undefined}>
                  <th scope="row">{line.label}</th><td>{line.inquiry || '—'}</td><td>{line.known || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="v2-quiet">{held.candidate.how}.</p>
          {onRelease ? (
            <div className="v2-move-actions">
              <Button disabled={pending} onClick={() => onRelease({ kind: 'contact', contact: held.candidate.id })}>Same person: {held.candidate.name}</Button>
              <Button variant="outline" disabled={pending} onClick={() => onRelease({ kind: 'contact', contact: null })}>Different person</Button>
              {notLead}
            </div>
          ) : null}
        </>
      ) : null}
      {held.reason === 'several_matches' ? (
        <>
          {onRelease ? (
            <RadioGroup value={choice} onValueChange={setChoice} aria-label="Who it is" disabled={pending}>
              {held.candidates.map((candidate) => (
                <div key={candidate.id} className="v2-move-stage">
                  <RadioGroupItem id={`${ids.choice}-${candidate.id}`} value={candidate.id} />
                  <Label htmlFor={`${ids.choice}-${candidate.id}`}>{candidate.name} · {candidate.how}</Label>
                </div>
              ))}
            </RadioGroup>
          ) : <ul className="v2-lines">{held.candidates.map((candidate) => <li key={candidate.id}>{candidate.name} · {candidate.how}</li>)}</ul>}
          {onRelease ? (
            <div className="v2-move-actions">
              <Button disabled={!choice || pending} onClick={() => onRelease({ kind: 'contact', contact: choice })}>
                {pending ? 'Saving…' : `It is ${held.candidates.find((candidate) => candidate.id === choice)?.name ?? '…'}`}
              </Button>
              <Button variant="outline" disabled={pending} onClick={() => onRelease({ kind: 'contact', contact: null })}>Someone else</Button>
              {notLead}
            </div>
          ) : null}
        </>
      ) : null}
      {held.reason === 'no_contact_details' && onRelease ? <div className="v2-move-actions">{notLead}</div> : null}
      {release?.state === 'failed' ? <p role="alert" className="text-destructive">{release.message}</p> : null}
      {onRelease ? <p className="v2-quiet">Nothing is written until you decide; then Add to CRM shows its plan.</p> : null}
    </section>
  );
}

function LeadPage({ lead, others, onSelect, onOpenPerson, onOpenDeal, statuses = defaultLeadStatuses, convertPlan, convert, onConvert, onRelease, release, onMark, mark, notes }: LeadsDeskProps & { lead: LeadDetail; others: readonly LeadRow[] }) {
  const labels = useV2Labels();
  const status = statusOf(statuses, lead.status);
  // The plan belongs to the inquiry and status it was opened at: once the conversion lands, it closes by itself.
  const at = `${lead.id}:${lead.status}`;
  const [openAt, setOpenAt] = useState<string | null>(null);
  // A held inquiry is decided first; Add to CRM comes after its release.
  const canConvert = Boolean(onConvert && convertPlan && convertPlan.pipelines.length > 0) && !lead.dealId && !closedStatuses.has(lead.status) && !lead.held;
  return (
    <div className="v2-record">
      <header className="v2-record-head">
        <Monogram initials={initialsOf(lead.name) || '?'} />
        <div>
          <h2>{lead.name}</h2>
          <p className="v2-record-line">{lead.received}</p>
          <p className="v2-status">
            <span aria-hidden className="v2-dot" data-tone={status.tone} />
            {status.label}
          </p>
        </div>
      </header>

      {(lead.contactId && onOpenPerson) || (lead.dealId && onOpenDeal) ? (
        <div className="v2-actions">
          {lead.contactId && onOpenPerson ? (
            <LinkButton onClick={() => onOpenPerson(lead.contactId!)}>Open in {labels.sections.people}</LinkButton>
          ) : null}
          {lead.dealId && onOpenDeal ? (
            <LinkButton onClick={() => onOpenDeal(lead.dealId!)}>Open the {labels.terms.deal.toLowerCase()}</LinkButton>
          ) : null}
        </div>
      ) : null}

      {lead.doNotContact || lead.wants || lead.reply?.length || (onMark && lead.status !== 'converted') ? (
        <section className="v2-block v2-move v2-answer" aria-label="Answer">
          {lead.doNotContact ? <p className="m-0 font-medium">Asked not to be contacted</p> : null}
          {lead.wants && !lead.doNotContact ? <p className="m-0">Wants the answer by {lead.wants}</p> : null}
          {lead.reply?.length ? <div className="v2-move-actions">
            {lead.reply.map(({ label, href }, index) => (
              <Button key={label} asChild variant={index ? 'outline' : 'default'}><a href={href} target={href.startsWith('https:') ? '_blank' : undefined} rel="noreferrer">{label}</a></Button>
            ))}
          </div> : null}
          {onMark && lead.status !== 'converted' ? <div className="v2-move-actions" role="group" aria-label="Mark as">
            <span className="v2-quiet">Mark as</span>
            {leadMarks.map(([key, label]) => (
              <Button key={key} variant="secondary" aria-pressed={lead.status === key}
                disabled={mark?.state === 'pending' || lead.status === key} onClick={() => onMark(key)}>{label}</Button>
            ))}
            {lead.status !== 'new' ? <Button variant="ghost" disabled={mark?.state === 'pending'} onClick={() => onMark('new')}>Back to New</Button> : null}
          </div> : null}
          {mark?.state === 'failed' ? <p role="alert" className="m-0">{mark.message}</p> : null}
          <p className="v2-quiet m-0">
            {lead.reply?.length ? 'A reply opens in your own mail program or messenger. ' : ''}{onMark ? 'A mark is your note; the CRM does not check that you answered.' : ''}
          </p>
        </section>
      ) : null}

      {lead.prepared ? (
        <section className="v2-block v2-move" aria-label="Prepared answer">
          <h3>Prepared answer, not sent</h3>
          <p className="v2-quiet m-0">{lead.prepared.by ? `Written by ${lead.prepared.by}. ` : ''}Nothing leaves the CRM. Read it, then copy it or open it in your own program.</p>
          {lead.prepared.subject ? <p className="m-0"><span className="v2-quiet">Subject</span> {lead.prepared.subject}</p> : null}
          <p className="v2-message-body">{lead.prepared.text}</p>
          {/* No aria-label: the visible words name the button, and they change to "Copied". */}
          <div className="v2-move-actions"><CopyButton value={lead.prepared.text} variant="outline" size="default" aria-label={undefined}>Copy the text</CopyButton></div>
        </section>
      ) : null}

      {lead.held ? <HeldReview key={`held:${lead.id}:${lead.held.reason}`} held={lead.held} release={release} onRelease={onRelease} /> : null}

      {canConvert && openAt === at ? (
        <ConvertPlan key={`convert:${at}`} lead={lead} plan={convertPlan!} convert={convert} onConvert={onConvert!}
          onCancel={() => setOpenAt(null)} />
      ) : canConvert ? (
        <div className="v2-move-bar">
          <Button onClick={() => setOpenAt(at)} disabled={convert?.state === 'pending'}>
            {convert?.state === 'pending' ? 'Adding…' : 'Add to CRM…'}
          </Button>
          {/* A conflict reads the inquiry again, which closes the plan: the reason stays beside the way back into it. */}
          {convert?.state === 'failed' ? <p className="v2-quiet m-0" role="alert">Not added: {convert.message}</p> : null}
        </div>
      ) : null}

      {lead.facts.length > 0 ? (
        <dl className="v2-fields">
          {lead.facts.map((fact) => (
            <div key={fact.label}>
              <dt>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}

      <section className="v2-block" aria-label="Message">
        <h3>Message</h3>
        {lead.message.trim() ? <p className="v2-message-body">{lead.message}</p> : <p className="v2-quiet">No message.</p>}
      </section>

      {notes ? <Notes notes={notes} at={lead.id} /> : null}

      {others.length > 0 ? (
        <section className="v2-block" aria-label="Other inquiries">
          <h3>Other inquiries from them</h3>
          <ul className="v2-lines">
            {others.map((row) => (
              <li key={row.id}>
                <LineButton onClick={onSelect && (() => onSelect(row.id))}>
                  <span className="v2-line-main">{row.source || 'Inquiry'}</span>
                  <span className="v2-quiet">{statusOf(statuses, row.status).label}</span>
                  <time>{row.time}</time>
                </LineButton>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function ConvertPlan({ lead, plan, convert, onConvert, onCancel }: {
  lead: LeadDetail; plan: LeadConvertPlan; convert?: LeadConvertState; onConvert: (convert: LeadConvert) => void; onCancel: () => void;
}) {
  const labels = useV2Labels();
  const ids = { title: useId(), contact: useId(), deal: useId(), evidence: useId(), note: useId() };
  const term = labels.terms.deal.toLowerCase();
  // A found client is a proposal: nothing is chosen for the operator when one exists.
  const [contact, setContact] = useState<string>(plan.match ? '' : 'new');
  const linked = Boolean(plan.match) && contact === plan.match?.id;
  const [deal, setDeal] = useState('');
  // Once the person is confirmed, their open deal comes first: a second one for the same business is the rarer case.
  const proposed = linked && plan.openDeal ? `link:${plan.openDeal.id}` : `new:${plan.pipelines[0]!.key}`;
  const dealChoice = deal === '' || (!linked && deal.startsWith('link:')) ? proposed : deal;
  const [evidence, setEvidence] = useState(plan.evidence);
  const pending = convert?.state === 'pending';
  const linking = dealChoice.startsWith('link:');
  const pipeline = plan.pipelines.find((item) => `new:${item.key}` === dealChoice);
  const ready = contact !== '' && (linking || (Boolean(pipeline) && evidence.trim() !== ''));
  return (
    <section className="v2-block v2-move" aria-labelledby={ids.title}>
      <h3 id={ids.title}>Add {lead.name} to the CRM</h3>
      <p className="v2-quiet">Check the plan; nothing is written until you confirm.</p>

      <Label id={ids.contact}>Contact</Label>
      <RadioGroup value={contact} onValueChange={setContact} aria-labelledby={ids.contact} disabled={pending}>
        {plan.match ? (
          <div className="v2-move-stage">
            <RadioGroupItem id={`${ids.contact}-link`} value={plan.match.id} />
            <Label htmlFor={`${ids.contact}-link`}>Link {plan.match.name} · {plan.match.how}</Label>
          </div>
        ) : null}
        {plan.match && plan.matchOnly ? null : (
          <div className="v2-move-stage">
            <RadioGroupItem id={`${ids.contact}-new`} value="new" />
            <Label htmlFor={`${ids.contact}-new`}>New contact {lead.name}, as a lead</Label>
          </div>
        )}
      </RadioGroup>

      <Label id={ids.deal}>{labels.terms.deal}</Label>
      <RadioGroup value={dealChoice} onValueChange={setDeal} aria-labelledby={ids.deal} disabled={pending}>
        {plan.openDeal && linked ? (
          <div className="v2-move-stage">
            <RadioGroupItem id={`${ids.deal}-link`} value={`link:${plan.openDeal.id}`} />
            <Label htmlFor={`${ids.deal}-link`}>Link {plan.openDeal.name} · {plan.openDeal.stage}</Label>
          </div>
        ) : null}
        {plan.pipelines.map((item) => (
          <div key={item.key} className="v2-move-stage">
            <RadioGroupItem id={`${ids.deal}-${item.key}`} value={`new:${item.key}`} />
            <Label htmlFor={`${ids.deal}-${item.key}`}>New in {item.name} · {item.firstStage}</Label>
          </div>
        ))}
      </RadioGroup>
      {pipeline ? <p className="v2-quiet">Next follow-up {plan.followUp}.</p> : null}

      {linking ? null : (
        <>
          <Label htmlFor={ids.evidence}>Stage evidence</Label>
          <Textarea id={ids.evidence} rows={2} value={evidence} required disabled={pending} aria-describedby={ids.note}
            onChange={(event) => setEvidence(event.target.value)} />
        </>
      )}
      <p id={ids.note} className="v2-quiet">
        {linking ? `The ${term} itself does not change. ` : ''}The inquiry stays as it came in. The same confirm sent twice makes no second {term}.
      </p>
      {convert?.state === 'failed' ? <p className="v2-quiet" role="alert">Not added: {convert.message}</p> : null}
      <div className="v2-move-actions">
        <Button disabled={!ready || pending} onClick={() => onConvert({
          contact: linked ? plan.match!.id : null,
          deal: linking ? { link: plan.openDeal!.id } : { pipeline: pipeline!.key },
          evidence: evidence.trim(),
        })}>
          {pending ? 'Adding…' : linking ? <span className="max-w-72 truncate">Link to {plan.openDeal!.name}</span> : 'Add to CRM'}
        </Button>
        <Button variant="ghost" onClick={onCancel} disabled={pending}>Cancel</Button>
      </div>
    </section>
  );
}
