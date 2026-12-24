'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { AssistantPanel, type AssistantEvent, type AssistantOpenProposal, type AssistantPanelProps, type AssistantProposalKind, type AssistantThreadCard, type AssistantTurn } from './assistant';

// The assistant panel wired to the CRM's assistant API. The host injects the client, bound to the
// generated `crm` functions in `apps/web`; this file knows only the wire shapes. The log is the truth: the session
// reads "events after seq N" while a run is going, keeps each event once by its seq, and stops reading when the run
// ends. Nothing here sends, applies or decides anything by itself: every command is the person's click.

export type AssistantWireEvent = Readonly<{ seq: number; kind: string; data: Record<string, unknown> }>;
export type AssistantWireRun = Readonly<{
  id: string; threadId: string; question: string; state: 'running' | 'answered' | 'stopped' | 'failed';
  lastSeq: number; events: readonly AssistantWireEvent[];
}>;
export type AssistantFocus = Readonly<{ kind: 'contact' | 'deal' | 'lead' | 'thread'; id: string }>;

export type AssistantClient = {
  access: () => Promise<{ use: boolean; runner: 'ready' | 'unavailable'; engine: string | null }>;
  threads: () => Promise<{ threads: readonly { id: string; title: string; updatedAt: string; active: boolean }[] }>;
  thread: (threadId: string) => Promise<{ id: string; runs: readonly AssistantWireRun[] }>;
  ask: (body: { commandId: string; threadId: string | null; question: string; focus: AssistantFocus | null }) => Promise<AssistantWireRun>;
  events: (runId: string, after: number) => Promise<{ state: AssistantWireRun['state']; lastSeq: number; events: readonly AssistantWireEvent[] }>;
  proposal: (id: string) => Promise<{ id: string; kind: AssistantProposalKind; targetKind: AssistantFocus['kind']; targetId: string; payload: Record<string, unknown> }>;
  stop: (runId: string, body: { commandId: string }) => Promise<AssistantWireRun>;
  decide: (runId: string, body: { commandId: string; approval: string; decision: 'allow' | 'deny' }) => Promise<AssistantWireRun>;
};

type Run = { id: string; question: string; state: AssistantWireRun['state']; lastSeq: number; events: AssistantEvent[] };

const KINDS = new Set(['status', 'text.delta', 'text', 'step.started', 'step.finished', 'approval.requested', 'proposal',
  'usage', 'error', 'done']);


// Match the native CRM assistant/events.py shape at this last UI boundary.
// Generated API/gateway validation is still required, but a malformed synthetic
// frame, stale cache or unexpected upstream result must never render a forged
// approval or advance a cursor beyond an event the user could not inspect.
const MAX_EVENT_TEXT = 100_000;
function validKnownEvent(event: AssistantWireEvent): boolean {
  const data = event.data;
  if (!data || typeof data !== 'object' || Array.isArray(data)) return false;
  const exact = (...fields: string[]) =>
    Object.keys(data).length === fields.length && fields.every(field => Object.hasOwn(data, field));
  const string = (field: string) =>
    typeof data[field] === 'string' && (data[field] as string).length <= MAX_EVENT_TEXT;
  const nonnegative = (field: string) =>
    Number.isSafeInteger(data[field]) && (data[field] as number) >= 0;
  switch (event.kind) {
    case 'status':
      return exact('state') && (data.state === 'running' || data.state === 'retrying');
    case 'text.delta':
    case 'text':
      return exact('text') && string('text');
    case 'step.started':
      return exact('id', 'title') && string('id') && string('title');
    case 'step.finished':
      return exact('id', 'ok') && string('id') && typeof data.ok === 'boolean';
    case 'approval.requested':
      return exact('id', 'title', 'reason') && string('id') && string('title') && string('reason');
    case 'proposal':
      return exact('id', 'kind', 'title', 'mixed') && string('id') && string('title') && typeof data.mixed === 'boolean' &&
        ['reply_draft', 'follow_up_date', 'stage_move', 'note'].includes(data.kind as string);
    case 'usage':
      return exact('input_tokens', 'output_tokens') && nonnegative('input_tokens') && nonnegative('output_tokens');
    case 'error':
      return exact('code', 'message') && string('message') &&
        ['signed_out', 'refused_tool', 'engine', 'timeout', 'unavailable', 'output', 'limit'].includes(data.code as string);
    case 'done':
      return exact('state') && ['answered', 'stopped', 'failed'].includes(data.state as string);
    default:
      // Unknown future kinds remain deliberately invisible, not rendered.
      return false;
  }
}

/**
 * Only a CONTIGUOUS sequence can advance the event cursor. The backend log is
 * authoritative and may deliver a limited page or reconnect after a lost
 * response. Skipping seq N because N+1 arrived first permanently loses a
 * message, a pending approval or a terminal receipt.
 *
 * Duplicated old sequences are ignored. Unknown event kinds are never shown
 * raw but still occupy their sequence number. Never advance over malformed
 * indices or a missing event.
 */
export function mergeEvents(run: Pick<Run, 'lastSeq' | 'events'>, incoming: readonly AssistantWireEvent[]) {
  let { lastSeq } = run;
  const events = [...run.events];
  let incomplete = false;
  // Validate the entire page's sort keys before sorting. A malformed
  // JavaScript/client frame (e.g. a Symbol or bigint seq) could otherwise throw
  // inside the comparator before the in-loop validation gets a chance to run.
  // Fail closed and re-read from the last safe event, never skip a seq.
  if (!Array.isArray(incoming) || incoming.some(event => !event || typeof event !== 'object' ||
      !Number.isSafeInteger(event.seq) || event.seq < 1 ||
      typeof event.kind !== 'string' || !event.kind || event.kind.length > 128)) {
    return { lastSeq, events, incomplete: true };
  }
  for (const event of [...incoming].sort((a, b) => a.seq - b.seq)) {
    if (event.seq <= lastSeq) continue;
    if (event.seq !== lastSeq + 1) { incomplete = true; break; }
    // Unknown future event kinds occupy a sequence number but never display.
    // Known malformed data, especially approvals, cannot consume that number.
    if (KINDS.has(event.kind) && !validKnownEvent(event)) { incomplete = true; break; }
    lastSeq = event.seq;
    if (KINDS.has(event.kind)) events.push({ kind: event.kind, data: event.data } as AssistantEvent);
  }
  return { lastSeq, events, incomplete };
}

function fromWire(wire: AssistantWireRun): Run {
  const received = mergeEvents({ lastSeq: 0, events: [] }, wire.events);
  const complete = !received.incomplete && Number.isSafeInteger(wire.lastSeq) &&
    received.lastSeq === wire.lastSeq;
  return {
    id: wire.id, question: wire.question,
    state: complete ? wire.state : 'running',
    lastSeq: received.lastSeq, events: received.events,
  };
}

function commandId() {
  return globalThis.crypto.randomUUID();
}

const statusOf = (error: unknown) => error instanceof Error && 'statusCode' in error ? Number(error.statusCode) : 0;
/** No answer, or a server that could not say: the command may have worked. Only then is it sent again, with the same id. */
const outcomeUnknown = (error: unknown) => { const status = statusOf(error); return status === 0 || status >= 500; };
const REPEATS = 3;

/** Sends one command until its outcome is known. The server answers a repeated id with the first result. */
async function untilKnown<T>(send: () => Promise<T>, pause: number, wanted: () => boolean): Promise<T> {
  for (let n = 0; ; n += 1) {
    try { return await send(); } catch (error) {
      if (n >= REPEATS || !outcomeUnknown(error)) throw error;
      await new Promise(resolve => { setTimeout(resolve, pause * (n + 1)); });
      if (!wanted()) throw error;
    }
  }
}

/** Why a question has no answer, in the person's words. */
function refusal(error: unknown): string {
  const status = statusOf(error);
  if (status === 429) {
    const body = error instanceof Error && 'response' in error ? error.response as { retryAfter?: unknown } | null : null;
    const seconds = body && typeof body.retryAfter === 'number' && body.retryAfter > 0 ? body.retryAfter : null;
    const again = seconds && new Date(Date.now() + seconds * 1000).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
    return again ? `Limit reached. Ask again after ${again}.` : 'Limit reached. Ask again later.';
  }
  if (status === 409) return 'The assistant is still answering in this thread, or cannot answer here now.';
  if (status === 400) return 'This question could not be sent. Make it shorter or change it.';
  return 'No answer from the CRM. Retry sends the same question once more; it is never answered twice.';
}

/** A proposal in the words of its card, or null when it is not what its kind says. */
function proposalView({ kind, payload }: { kind: AssistantProposalKind; payload: Record<string, unknown> }) {
  const text = (name: string) => typeof payload[name] === 'string' && payload[name] ? payload[name] as string : null;
  if (kind === 'reply_draft' || kind === 'note') {
    const words = text('text');
    return words ? { text: words, facts: [], caution: payload.do_not_contact === 'unknown' ? 'The CRM does not know whether this person may be contacted.' : null } : null;
  }
  if (kind === 'follow_up_date') {
    const on = text('on');
    return on ? { text: null, facts: [['Next follow-up', on]] as const, caution: payload.do_not_follow_up === 'unknown' ? 'The CRM does not know whether these people may be followed up.' : null } : null;
  }
  const stage = text('stage'), evidence = text('evidence');
  return stage && evidence ? { text: null, facts: [['Why', evidence]] as const, caution: payload.final === true ? 'This stage closes the deal.' : null } : null;
}

type Ask = Parameters<AssistantClient['ask']>[0];

export type AssistantSessionProps = Omit<AssistantPanelProps,
  'engine' | 'turns' | 'availability' | 'connection' | 'view' | 'threads' | 'onSend' | 'onStop' | 'onRetry' | 'onApprove'
  | 'onDeny' | 'onOpenProposal' | 'opened' | 'onHistory' | 'onBack' | 'onNewThread' | 'onOpenThread'> & {
  client: AssistantClient;
  focus?: AssistantFocus | null;
  /** Where a proposal's record is in the host, or null when it has no address. */
  recordHref?: (record: AssistantFocus) => string | null;
  /** How often a running run's log is read, in milliseconds. */
  pollMs?: number;
  /** Authenticated host supplies tenant/project/actor/session identity; remount on any change. */
  scopeKey?: string;
};

const ENGINE: Record<string, string> = { claude: 'Claude Code', codex: 'Codex' };

function accessRefused(error: unknown): boolean {
  return error instanceof Error && 'statusCode' in error &&
    (error.statusCode === 401 || error.statusCode === 403);
}

/**
 * Drop all previous turns on a project/account/session transition. The real
 * authenticated Web host MUST provide a key containing current tenant,
 * project, principal and sessionVersion. The fallback is for synthetic
 * Storybook demos, never a substitute for a current Django grant.
 */
export function AssistantSession({ scopeKey, ...props }: AssistantSessionProps) {
  return <AssistantSessionInner key={JSON.stringify([props.project, scopeKey ?? null])} {...props} />;
}

function AssistantSessionInner({ client, focus = null, pollMs = 1000, recordHref, ...panel }:
  Omit<AssistantSessionProps, 'scopeKey'>) {
  // No eager ability to send: the first current project grant has NOT arrived.
  const [availability, setAvailability] = useState<AssistantPanelProps['availability']>('checking');
  const [sourceClient, setSourceClient] = useState(client);
  const clientCurrent = sourceClient === client;
  const scopeEpoch = useRef(0);
  const [engine, setEngine] = useState('Assistant');
  const [threadId, setThreadId] = useState<string | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [connection, setConnection] = useState<'live' | 'reconnecting'>('live');
  // Bumped after a failed read, so the next read is scheduled even when the notice is already shown.
  const [attempt, setAttempt] = useState(0);
  const [view, setView] = useState<'thread' | 'history'>('thread');
  const [threads, setThreads] = useState<AssistantThreadCard[]>([]);
  const lastQuestion = useRef('');
  // A question on its way: shown at once, and kept with its command id until its outcome is known.
  const [asking, setAsking] = useState<{ body: Ask; error: string | null } | null>(null);
  // The proposals the person opened, by id. Read when they open one, never before.
  const [opened, setOpened] = useState<Readonly<Record<string, AssistantOpenProposal>>>({});
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const currentEpoch = ++scopeEpoch.current;
    setSourceClient(client);
    setAvailability('checking');
    setEngine('Assistant');
    setThreadId(null);
    setRuns([]);
    setThreads([]);
    setView('thread');
    setConnection('live');
    setAsking(null);
    setOpened({});
    lastQuestion.current = '';
    client.access().then((access) => {
      if (cancelled || !live.current || scopeEpoch.current !== currentEpoch) return;
      setEngine(access.engine ? ENGINE[access.engine] ?? access.engine : 'Assistant');
      setAvailability(!access.use ? 'no_access' : access.runner === 'ready' ? 'ready' : 'signed_out');
    }, () => {
      if (!cancelled && live.current && scopeEpoch.current === currentEpoch) setAvailability('no_access');
    });
    return () => { cancelled = true; };
  }, [client]);

  const running = clientCurrent && availability === 'ready'
    ? runs.find((run) => run.state === 'running') : undefined;
  useEffect(() => {
    if (!running) return undefined;
    let stopped = false;
    const epoch = scopeEpoch.current;
    const timer = setTimeout(() => {
      client.events(running.id, running.lastSeq).then((page) => {
        if (stopped || !live.current || scopeEpoch.current !== epoch) return;
        // A page's lastSeq is the RUN'S high water, not the last item in a
        // limited batch. The panel may only become terminal once it has every
        // event through that high water, with no holes or invalid sequence.
        if (!Number.isSafeInteger(page.lastSeq) || page.lastSeq < running.lastSeq ||
            !Array.isArray(page.events)) {
          setConnection('reconnecting');
          setAttempt(n => n + 1);
          return;
        }
        const merged = mergeEvents(running, page.events);
        if (merged.lastSeq > page.lastSeq) {
          setConnection('reconnecting');
          setAttempt(n => n + 1);
          return;
        }
        const missing = merged.incomplete || merged.lastSeq < page.lastSeq;
        setConnection(missing ? 'reconnecting' : 'live');
        setRuns(current => current.map(run => run.id !== running.id ? run : {
          ...run, lastSeq: merged.lastSeq, events: merged.events,
          state: missing ? 'running' : page.state,
        }));
        if (missing) setAttempt(n => n + 1);
      }, (error: unknown) => {
        if (stopped || !live.current || scopeEpoch.current !== epoch) return;
        if (accessRefused(error)) {
          setAvailability('no_access');
          setThreadId(null);
          setRuns([]);
          setThreads([]);
          setConnection('live');
        } else {
          setConnection('reconnecting');
          setAttempt(n => n + 1);
        }
      });
    }, pollMs);
    return () => { stopped = true; clearTimeout(timer); };
  }, [client, running, pollMs, attempt]);

  const failure = useCallback((error: unknown, epoch: number) => {
    if (!live.current || scopeEpoch.current !== epoch) return;
    if (accessRefused(error)) {
      setAvailability('no_access');
      setThreadId(null);
      setRuns([]);
      setThreads([]);
      lastQuestion.current = '';
      setConnection('live');
    } else {
      setConnection('reconnecting');
    }
  }, []);

  const put = useCallback((wire: AssistantWireRun) => {
    if (!live.current) return;
    setThreadId(wire.threadId);
    setRuns((current) => current.some((run) => run.id === wire.id)
      ? current.map(run => {
        if (run.id !== wire.id) return run;
        const merged = mergeEvents(run, wire.events);
        const complete = !merged.incomplete && merged.lastSeq === wire.lastSeq;
        return {
          ...run, lastSeq: merged.lastSeq, events: merged.events,
          state: complete ? wire.state : 'running',
        };
      })
      : [...current, fromWire(wire)]);
  }, []);

  const submit = useCallback((body: Ask) => {
    if (!clientCurrent || availability !== 'ready' || !live.current) return;
    const epoch = scopeEpoch.current;
    const wanted = () => live.current && scopeEpoch.current === epoch;
    setAsking({ body, error: null });
    untilKnown(() => client.ask(body), pollMs, wanted).then(
      wire => { if (wanted()) { setAsking(null); put(wire); } },
      error => {
        if (!wanted()) return;
        if (accessRefused(error)) { setAsking(null); failure(error, epoch); } else setAsking({ body, error: refusal(error) });
      });
  }, [client, clientCurrent, availability, pollMs, put, failure]);
  const send = useCallback((text: string) => {
    lastQuestion.current = text;
    submit({ commandId: commandId(), threadId, question: text, focus });
  }, [threadId, focus, submit]);

  const decide = useCallback((approval: string, decision: 'allow' | 'deny') => {
    if (!clientCurrent || availability !== 'ready' || !live.current) return;
    const asking = [...runs].reverse().find((run) => run.events.some(
      (event) => event.kind === 'approval.requested' && event.data.id === approval));
    if (asking) {
      const epoch = scopeEpoch.current, body = { commandId: commandId(), approval, decision };
      const wanted = () => live.current && scopeEpoch.current === epoch;
      untilKnown(() => client.decide(asking.id, body), pollMs, wanted).then(
        wire => {
          if (!wanted()) return;
          // Allowing starts another run, but always in this conversation. Anything else is not shown.
          if (wire.threadId === threadId) put(wire); else failure(new Error('A run of another thread'), epoch);
        },
        error => failure(error, epoch));
    }
  }, [client, clientCurrent, availability, runs, threadId, pollMs, put, failure]);

  const openProposal = useCallback((id: string) => {
    if (!clientCurrent || availability !== 'ready' || !live.current) return;
    const epoch = scopeEpoch.current;
    const show = (value: AssistantOpenProposal) => { if (live.current && scopeEpoch.current === epoch) setOpened(current => ({ ...current, [id]: value })); };
    show({ state: 'loading' });
    client.proposal(id).then(found => {
      const view = found.id === id ? proposalView(found) : null;
      show(view ? { state: 'ready', ...view, href: recordHref?.({ kind: found.targetKind, id: found.targetId }) ?? null, record: found.targetKind } : { state: 'unavailable' });
    }, error => { if (accessRefused(error)) failure(error, epoch); else show({ state: 'unavailable' }); });
  }, [client, clientCurrent, availability, recordHref, failure]);

  const openThread = useCallback((id: string) => {
    if (!clientCurrent || availability !== 'ready' || !live.current) return;
    const epoch = scopeEpoch.current;
    client.thread(id).then((thread) => {
      if (!live.current || scopeEpoch.current !== epoch) return;
      setThreadId(thread.id);
      setRuns(thread.runs.map(fromWire));
      setView('thread');
    }, error => failure(error, epoch));
  }, [client, clientCurrent, availability, failure]);

  const history = useCallback(() => {
    if (!clientCurrent || availability !== 'ready' || !live.current) return;
    const epoch = scopeEpoch.current;
    client.threads().then((page) => {
      if (!live.current || scopeEpoch.current !== epoch) return;
      setThreads(page.threads.map(t => ({
        id: t.id, title: t.title,
        meta: t.active ? 'Answering now' : new Date(t.updatedAt).toLocaleString(),
      })));
      setView('history');
    }, error => failure(error, epoch));
  }, [client, clientCurrent, availability, failure]);

  const canView = clientCurrent && availability === 'ready';
  const turns: AssistantTurn[] = (canView ? runs : []).map(run => ({
    id: run.id, question: run.question || 'Continue after your approval', events: run.events,
  }));
  if (canView && asking) turns.push({ id: asking.body.commandId, question: asking.body.question, events: asking.error === null ? []
    : [{ kind: 'error', data: { code: 'unavailable', message: asking.error } }, { kind: 'done', data: { state: 'failed' } }] });

  return (
    <AssistantPanel {...panel} engine={canView ? engine : 'Assistant'} turns={turns}
      availability={clientCurrent ? availability : 'checking'}
      connection={canView ? connection : 'live'}
      view={canView ? view : 'thread'} threads={canView ? threads : []}
      onSend={send}
      onStop={() => {
        if (!running || !canView) return;
        const epoch = scopeEpoch.current, body = { commandId: commandId() };
        untilKnown(() => client.stop(running.id, body), pollMs, () => live.current && scopeEpoch.current === epoch).then(
          wire => { if (live.current && scopeEpoch.current === epoch) put(wire); },
          error => failure(error, epoch));
      }}
      onRetry={() => {
        // A question whose outcome is unknown keeps its id: if it was heard, its run comes back.
        if (canView && asking?.error) submit(asking.body);
        else if (canView && lastQuestion.current) send(lastQuestion.current);
      }}
      onApprove={(id) => decide(id, 'allow')}
      onDeny={(id) => decide(id, 'deny')}
      onOpenProposal={openProposal} opened={canView ? opened : {}}
      onHistory={history}
      onBack={() => setView('thread')}
      onNewThread={() => { if (canView) { setThreadId(null); setRuns([]); setAsking(null); setOpened({}); setView('thread'); } }}
      onOpenThread={openThread} />
  );
}
