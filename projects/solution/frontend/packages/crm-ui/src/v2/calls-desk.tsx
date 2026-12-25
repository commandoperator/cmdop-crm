import { useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import {
  Badge, Button, Capsule, CapsuleButton, Item, NoSelection, PanelLayoutProvider, ToolbarSpacer, ToolbarTitle, WindowToolbar,
  usePanel, type PanelSpec,
} from '@djangocfg/ui-core/components';
import { Copy, Link2, PanelRight, Plus, UserPlus, Video } from 'lucide-react';
import { callStateWords, type CallState as ThreadCallState } from '@reforms-crm/conversations';
import type { DeskCount } from '../desk';
import { Monogram, PhoneBack, V2Shell, initialsOf, mailCountText, useV2Labels } from './shell';

// CRM V2 Calls. The Desk's
// frame: queues | list | call | people on the call. The component never fetches: the host passes the
// Django reads  and handlers; an action without a handler is not drawn.

export type CallQueue = 'live' | 'follow-up' | 'all';
export const callQueueLabel: Record<CallQueue, string> = { live: 'Live', 'follow-up': 'Needs follow-up', all: 'All calls' };

/** live: in progress; working: summary being made; held: waits for the spend cap; ready; failed; unopened: link sent, nobody came. */
export type CallState = ThreadCallState;
const stateWord = callStateWords;

export type CallRow = Readonly<{
  id: string;
  /** The room title, or the host's "Call at 14:02". */
  title: string;
  /** Host text: who was on it ("Anna Keller, guest"). */
  people: string;
  /** Host text ("14:02", "Mon"); the component reads no clock. */
  time: string;
  /** Host text ("14 min"); none while live or never held. */
  duration?: string;
  state: CallState;
  /** Guests not yet tied to People; shown as an accent note. */
  unlinkedGuests?: number;
  /** Host group heading ("Now", "Today", "Earlier"); a heading shows where it changes. */
  group?: string;
}>;

export type CallListState = { state: 'ready'; rows: readonly CallRow[] } | { state: 'loading' | 'unavailable' | 'denied' };

export type CallSeat = Readonly<{
  id: string;
  name: string;
  /** staff; client: the person of a personal link; linked: a guest tied to People; guest: not tied yet. */
  kind: 'staff' | 'client' | 'linked' | 'guest';
  /** As the guest typed it. */
  email?: string;
  /** People here holding the guest's address: offered, never applied. */
  suggestions?: readonly { contactId: string; name: string }[];
  contactId?: string;
  /** The person of a personal link holds the seat now; the host may let another device take it. */
  canFree?: boolean;
  /** Host status for this seat ("Adding to People…", a refusal in plain words). */
  notice?: string;
}>;

export type CallStep = Readonly<{
  text: string;
  owner?: string;
  due?: string;
  task?: Readonly<{ title: string; completed: boolean }>;
}>;
export type TranscriptLine = Readonly<{
  id: string;
  at: string;
  /** Offset from the start of this recording. Never parse the display label. */
  startMs?: number;
  speaker: string;
  text: string;
}>;

export type CallDetail = Readonly<{
  title: string;
  /** Host text: "Tue 16 Dec, 14:02 · 14 min". */
  when: string;
  state: CallState;
  recorded: boolean;
  seats: readonly CallSeat[];
  summary?: string;
  nextSteps?: readonly CallStep[];
  /** Host-made URL of the audio (private stream); without it no player is drawn. */
  audioSrc?: string;
  audioNote?: string;
  transcript?: readonly TranscriptLine[];
}>;

export type CallDetailState = { state: 'ready'; call: CallDetail } | { state: 'empty' | 'loading' | 'unavailable' };

export type CallsDeskProps = {
  counts: Readonly<Record<CallQueue, DeskCount>>;
  queue: CallQueue;
  list: CallListState;
  selectedId?: string | null;
  detail: CallDetailState;
  phoneView?: 'queues' | 'list' | 'call';
  onSelect?: (id: string) => void;
  onBack?: () => void;
  onNewCall?: () => void;
  onJoin?: () => void;
  onCopyLink?: () => void;
  onCopySummary?: () => void;
  /** The host owns the draft and returns any linked task with the same step. */
  onMakeTask?: (step: CallStep) => void;
  onOpenTask?: (step: CallStep) => void;
  onAddPerson?: (seatId: string) => void;
  onLinkPerson?: (seatId: string, contactId: string) => void;
  /** Opens "Link to existing" search for a guest with no suggestion. */
  onFindPerson?: (seatId: string) => void;
  onUnlink?: (seatId: string) => void;
  onOpenPerson?: (contactId: string) => void;
  /** Offered in a live call for an invited person who already joined: their link then opens on another device. */
  onFreeSeat?: (seatId: string) => void;
};

const panels: readonly PanelSpec[] = [
  { id: 'person', defaultOpen: true, size: 280, priority: 1, collapsedMode: 'hidden', phoneMode: 'hidden' },
];

export function CallsDesk(props: CallsDeskProps) {
  return (
    <PanelLayoutProvider panels={panels} contentMinWidth={960} phoneQuery="(max-width: 760px)" cookieName="crm_v2_panels" className="contents v2-columns">
      <CallsBody {...props} />
    </PanelLayoutProvider>
  );
}

function CallsBody(props: CallsDeskProps) {
  const labels = useV2Labels();
  const panel = usePanel('person');
  const { counts, queue, list, selectedId = null, detail, phoneView = 'list' } = props;
  const ready = detail.state === 'ready' ? detail.call : null;
  return (
    <V2Shell layout="mail" phoneView={phoneView === 'call' ? 'detail' : phoneView}>
      <section className="v2-list v2-pane bg-background" aria-label={callQueueLabel[queue]}>
        <header className="mac-toolbar v2-list-head v2-call-list-head">
          <PhoneBack onBack={props.onBack} label={labels.menu} />
          <ToolbarTitle title={callQueueLabel[queue]} subtitle={listSubtitle(list, counts[queue])} />
          <ToolbarSpacer />
          {props.onNewCall ? (
            <Capsule><CapsuleButton icon={<Plus aria-hidden />} label="New call" onClick={props.onNewCall} /></Capsule>
          ) : null}
        </header>
        <CallList list={list} selectedId={selectedId} onSelect={props.onSelect} />
      </section>

      <article className="v2-reader v2-pane bg-background" aria-label="Call" data-person-inline={panel.mode !== 'open' || undefined}>
        <WindowToolbar label="Call actions" className="v2-toolbar">
          <PhoneBack onBack={props.onBack} label={callQueueLabel[queue]} />
          {ready ? (
            <>
              {ready.state === 'live' && props.onCopyLink ? (
                <Capsule><CapsuleButton icon={<Link2 aria-hidden />} label="Copy link" onClick={props.onCopyLink} /></Capsule>
              ) : null}
              {ready.summary && props.onCopySummary ? (
                <Capsule><CapsuleButton icon={<Copy aria-hidden />} label="Copy summary" onClick={props.onCopySummary} /></Capsule>
              ) : null}
            </>
          ) : null}
          <ToolbarSpacer />
          {ready && !panel.yielded ? (
            <span className="contents [@media(max-width:760px)]:hidden">
              <Capsule><CapsuleButton icon={<PanelRight aria-hidden />} label="People on the call" {...panel.toggleProps} /></Capsule>
            </span>
          ) : null}
          {ready?.state === 'live' && props.onJoin ? <Button onClick={props.onJoin}><Video aria-hidden />Join</Button> : null}
        </WindowToolbar>
        <div className="v2-pane-scroll">
          {ready ? <CallBody key={selectedId} call={ready} props={props} inlineSeats={panel.mode !== 'open'} /> : (
            <NoSelection>
              {{ empty: 'No Call Selected', loading: 'Loading call…', unavailable: 'This call cannot be read right now.' }[detail.state as 'empty' | 'loading' | 'unavailable']}
            </NoSelection>
          )}
        </div>
      </article>

      <aside {...panel.panelProps} hidden={!ready || panel.mode !== 'open' || undefined} className="v2-inspector bg-background" aria-label="People on the call">
        {ready ? <div className="px-4 py-5"><SeatList seats={ready.seats} props={props} /></div> : null}
      </aside>
    </V2Shell>
  );
}

function listSubtitle(list: CallListState, count: DeskCount): string | undefined {
  const known = mailCountText(count) || (list.state === 'ready' ? String(list.rows.length) : '');
  if (!known) return undefined;
  return known === '1' ? '1 call' : `${known} calls`;
}

function StateLine({ state }: { state: CallState }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span aria-hidden className={`size-1.5 rounded-full ${state === 'live' ? 'bg-destructive' : state === 'failed' ? 'bg-foreground' : 'bg-muted-foreground'}`} />
      {stateWord[state]}
    </span>
  );
}

function CallList({ list, selectedId, onSelect }: { list: CallListState; selectedId: string | null; onSelect?: (id: string) => void }) {
  const ref = useRef<HTMLUListElement>(null);
  if (list.state !== 'ready') {
    const text = { loading: 'Loading calls…', unavailable: 'Calls are unavailable right now.', denied: 'You do not have access to calls in this project.' }[list.state];
    return <p className="px-6 py-4 text-sm text-muted-foreground" role="status">{text}</p>;
  }
  if (list.rows.length === 0) return <p className="px-6 py-4 text-sm text-muted-foreground">No calls here.</p>;
  const rows = list.rows;
  function onKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey || !onSelect) return;
    const step = event.key === 'ArrowDown' || event.key === 'j' ? 1 : event.key === 'ArrowUp' || event.key === 'k' ? -1 : 0;
    if (!step) return;
    const current = (event.target as HTMLElement).dataset.row ?? selectedId;
    const next = rows[Math.min(Math.max(rows.findIndex((row) => row.id === current) + step, 0), rows.length - 1)];
    if (!next) return;
    event.preventDefault();
    onSelect(next.id);
    ref.current?.querySelector<HTMLElement>(`[data-row="${CSS.escape(next.id)}"]`)?.focus();
  }
  const focusable = rows.some((row) => row.id === selectedId) ? selectedId : rows[0]!.id;
  return (
    <ul className="v2-rows v2-pane-scroll" aria-label="Calls" ref={ref} onKeyDown={onKeyDown}>
      {rows.map((row, index) => {
        const starts = Boolean(row.group && row.group !== rows[index - 1]?.group);
        return (
          <li key={row.id} className={starts ? 'v2-group-start' : undefined}>
            {starts ? <p className="px-3 pb-1 pt-3 text-xs font-semibold text-muted-foreground" aria-hidden>{row.group}</p> : null}
            <Item asChild size="sm" className="v2-row relative grid w-full cursor-default gap-0 py-2 pl-5 pr-3 text-left [@media(max-width:760px)]:aria-[current=true]:bg-transparent [@media(max-width:760px)]:aria-[current=true]:text-foreground">
              <button type="button" aria-current={row.id === selectedId ? 'true' : undefined} tabIndex={row.id === focusable ? 0 : -1}
                data-row={row.id} onClick={() => onSelect?.(row.id)}>
                {row.state === 'live' ? <span className="absolute left-1.5 top-[0.9rem] size-2 rounded-full bg-destructive"><span className="sr-only">Live</span></span> : null}
                <span className="flex items-baseline justify-between gap-2">
                  <strong className="truncate text-base font-semibold">{row.title}</strong>
                  <time className="shrink-0 text-xs text-muted-foreground">{row.time}</time>
                </span>
                <span className="truncate text-sm">{row.people}</span>
                <span className="text-sm text-muted-foreground">
                  <StateLine state={row.state} />{row.duration ? ` · ${row.duration}` : null}
                </span>
                {row.unlinkedGuests ? (
                  <Badge variant="secondary" className="v2-tag mt-1 w-fit">
                    {row.unlinkedGuests === 1 ? '1 guest not in People' : `${row.unlinkedGuests} guests not in People`}
                  </Badge>
                ) : null}
              </button>
            </Item>
          </li>
        );
      })}
    </ul>
  );
}

const pending: Partial<Record<CallState, string>> = {
  live: 'The summary and transcript appear here after the call ends.',
  working: 'The summary and transcript are being made. This usually takes a few minutes.',
  held: 'The summary waits: this month’s spend limit for summaries is reached. The recording is kept.',
  failed: 'This recording could not be processed. The audio is kept if it was saved.',
  unopened: 'The link was sent, but nobody joined.',
};

function CallBody({ call, props, inlineSeats }: { call: CallDetail; props: CallsDeskProps; inlineSeats: boolean }) {
  return (
    <div className="v2-thread grid grid-cols-1 gap-6 px-6 py-5 [overflow-wrap:anywhere] [@media(761px<=width<900px)]:px-3">
      <header>
        <h2 className="text-xl font-semibold tracking-tight">{call.title}</h2>
        <p className="mt-1 flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
          <StateLine state={call.state} />
          <span>· {call.when}</span>
          {call.recorded ? <span>· Recorded</span> : null}
        </p>
      </header>
      {inlineSeats ? <section aria-label="People on the call"><SeatList seats={call.seats} props={props} /></section> : null}
      {pending[call.state] && (call.recorded || call.state === 'unopened') ? <p className="text-sm text-muted-foreground" role="status">{pending[call.state]}</p> : null}
      {call.summary ? (
        <section>
          <h3 className="mb-1 text-sm font-semibold">Summary</h3>
          <p className="text-base leading-relaxed">{call.summary}</p>
        </section>
      ) : null}
      {call.nextSteps?.length ? (
        <section>
          <h3 className="mb-1 text-sm font-semibold">Next steps</h3>
          <ul className="grid gap-1.5">
            {call.nextSteps.map((step, index) => (
              <li key={index} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-base">
                <span className="min-w-0 flex-1 basis-48 [overflow-wrap:anywhere]">{step.text}
                  {step.owner || step.due ? <span className="block text-sm text-muted-foreground">{[step.owner, step.due].filter(Boolean).join(' · ')}</span> : null}
                </span>
                {step.task ? (
                  <span className="flex min-w-0 max-w-full items-center gap-2 text-sm">
                    <Badge variant="secondary">{step.task.completed ? 'Completed' : 'Open'}</Badge>
                    {props.onOpenTask ? (
                      <Button variant="link" className="h-auto min-w-0 px-0" aria-label={'Open task: ' + step.task.title}
                        onClick={() => props.onOpenTask?.(step)}>
                        <span className="truncate">{step.task.title}</span>
                      </Button>
                    ) : <span className="[overflow-wrap:anywhere]">{step.task.title}</span>}
                  </span>
                ) : props.onMakeTask ? (
                  <Button variant="outline" size="sm" aria-label={'Make task: ' + step.text} onClick={() => props.onMakeTask?.(step)}>
                    <Plus aria-hidden />Make task
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <CallTranscript key={call.audioSrc} call={call} />
    </div>
  );
}

function CallTranscript({ call }: { call: CallDetail }) {
  const player = useRef<HTMLAudioElement>(null);
  const pending = useRef<number | null>(null);
  const [failed, setFailed] = useState(false);
  const [notice, setNotice] = useState('');
  useLayoutEffect(() => {
    const audio = player.current;
    if (!audio) return;
    // Phone Back hides the reader without unmounting the current detail.
    const observer = new ResizeObserver(() => {
      if (!audio.getClientRects().length) audio.pause();
    });
    observer.observe(audio);
    return () => {
      observer.disconnect();
      audio.pause();
    };
  }, []);

  function seek(seconds: number) {
    const audio = player.current;
    if (!audio) return;
    setNotice('');
    if (audio.readyState === 0) {
      const loading = pending.current !== null;
      pending.current = seconds;
      if (!loading) audio.load();
      return;
    }
    pending.current = null;
    if (seconds >= audio.duration) {
      setNotice('This point is outside the recording.');
      return;
    }
    // Seeking preserves the current playback state. Only Play starts audio.
    audio.currentTime = seconds;
    audio.scrollIntoView({ block: 'nearest' });
  }

  return <>
    {call.audioSrc ? (
      <section>
        <h3 className="mb-1 text-sm font-semibold">Recording</h3>
        {call.audioNote && <p className="mb-2 text-sm text-muted-foreground">{call.audioNote}</p>}
        <audio ref={player} hidden={failed} controls preload="none" src={call.audioSrc} className="w-full min-w-0 max-w-full" aria-label="Call recording"
          onLoadedMetadata={() => { if (pending.current !== null) seek(pending.current); }}
          onError={() => { pending.current = null; setFailed(true); setNotice('Recording unavailable.'); }} />
        {notice && <p role="status" className="text-sm text-muted-foreground">{notice}</p>}
      </section>
    ) : null}
    {call.transcript?.length ? (
      <section>
        <h3 className="mb-2 text-sm font-semibold">Transcript</h3>
        <ol className="grid gap-3">
          {call.transcript.map(line => (
            <li key={line.id} className="grid grid-cols-[max-content_minmax(0,1fr)] items-start gap-2">
              {call.audioSrc && !failed && line.startMs !== undefined && Number.isFinite(line.startMs) && line.startMs >= 0 ? (
                <Button variant="link" className="h-auto min-w-12 px-1 py-1 text-sm tabular-nums" aria-label={'Seek to ' + line.at}
                  onClick={() => seek(line.startMs! / 1000)}>{line.at}</Button>
              ) : <span className="min-w-12 pt-0.5 text-xs tabular-nums text-muted-foreground">{line.at}</span>}
              <p className="text-base [overflow-wrap:anywhere]"><strong className="font-semibold">{line.speaker}</strong><br />{line.text}</p>
            </li>
          ))}
        </ol>
      </section>
    ) : null}
  </>;
}

const kindWord: Record<CallSeat['kind'], string> = { staff: 'Host', client: 'Invited by link', linked: 'Linked to People', guest: 'Guest' };

function SeatList({ seats, props }: { seats: readonly CallSeat[]; props: CallsDeskProps }) {
  const labels = useV2Labels();
  const people = labels.sections.people;
  return (
    <div className="grid grid-cols-1 gap-4 [overflow-wrap:anywhere]">
      <h3 className="text-sm font-semibold">People on the call</h3>
      <ul className="grid grid-cols-1 gap-4">
        {seats.map((seat) => (
          <li key={seat.id} className="grid grid-cols-1 gap-1">
            <div className="flex items-center gap-2">
              <Monogram initials={initialsOf(seat.name)} size="small" />
              <div className="min-w-0">
                <p className="font-semibold">{seat.name}</p>
                <p className="text-sm text-muted-foreground">
                  {seat.kind === 'guest' ? `Not in ${people} yet` : kindWord[seat.kind]}
                  {seat.email && <span className="block">{seat.email}</span>}
                </p>
              </div>
            </div>
            {seat.kind === 'guest' ? (
              <div className="grid grid-cols-1 justify-items-start gap-0.5 pl-9">
                {seat.suggestions?.map((match) => props.onLinkPerson ? (
                  <Button key={match.contactId} variant="link" className="h-auto max-w-full whitespace-normal px-0 text-left" onClick={() => props.onLinkPerson?.(seat.id, match.contactId)}>
                    <Link2 aria-hidden />Same address as {match.name}: link
                  </Button>
                ) : null)}
                {!seat.suggestions?.length && props.onAddPerson ? (
                  <Button variant="link" className="h-auto px-0" onClick={() => props.onAddPerson?.(seat.id)}><UserPlus aria-hidden />Add to {people}</Button>
                ) : null}
                {props.onFindPerson ? (
                  <Button variant="link" className="h-auto px-0" onClick={() => props.onFindPerson?.(seat.id)}>Link to existing…</Button>
                ) : null}
              </div>
            ) : null}
            {(seat.kind === 'linked' || seat.kind === 'client') && seat.contactId ? (
              <div className="flex flex-wrap gap-x-3 pl-9">
                {props.onOpenPerson ? <Button variant="link" className="h-auto px-0" onClick={() => props.onOpenPerson?.(seat.contactId!)}>Open in {people}</Button> : null}
                {seat.canFree && props.onFreeSeat ? <Button variant="link" className="h-auto px-0" onClick={() => props.onFreeSeat?.(seat.id)}>Let another device join</Button> : null}
                {seat.kind === 'linked' && props.onUnlink ? <Button variant="link" className="h-auto px-0 text-muted-foreground" onClick={() => props.onUnlink?.(seat.id)}>Unlink</Button> : null}
              </div>
            ) : null}
            {seat.notice ? <p className="pl-9 text-sm text-muted-foreground" role="status">{seat.notice}</p> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
