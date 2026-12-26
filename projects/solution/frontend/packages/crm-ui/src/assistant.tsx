import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { Button, CopyButton } from '@djangocfg/ui-core/components';
import { ArrowLeft, History, Paperclip, Plus, X } from 'lucide-react';
import { AssistantAnswer } from './assistant-answer';
// Here and not in the entry: a bundler skips an entry that only passes names on, and its styles with it.
import './assistant.css';

// The CRM assistant panel on the engine-neutral events
// (`cmdop_crm/crm/apps/assistant/events.schema.json`). The host owns the thread, the stream and every command;
// the panel only shows events and calls back. It never sends, applies or reads anything by itself.

export type AssistantProposalKind = 'reply_draft' | 'follow_up_date' | 'stage_move' | 'note';
export type AssistantErrorCode = 'signed_out' | 'refused_tool' | 'engine' | 'timeout' | 'unavailable' | 'output' | 'limit';
export type AssistantEvent =
  | { kind: 'status'; data: { state: 'running' | 'retrying' } }
  | { kind: 'text.delta' | 'text'; data: { text: string } }
  | { kind: 'step.started'; data: { id: string; title: string } }
  | { kind: 'step.finished'; data: { id: string; ok: boolean } }
  | { kind: 'approval.requested'; data: { id: string; title: string; reason: string } }
  | { kind: 'proposal'; data: { id: string; kind: AssistantProposalKind; title: string; /** The conversation also read another client's records. */ mixed: boolean } }
  | { kind: 'usage'; data: { input_tokens: number; output_tokens: number } }
  | { kind: 'error'; data: { code: AssistantErrorCode; message: string } }
  | { kind: 'done'; data: { state: 'answered' | 'stopped' | 'failed' } };

export type AssistantTurn = Readonly<{ id: string; question: string; files?: readonly string[]; events: readonly AssistantEvent[] }>;
export type AssistantTurnState = 'running' | 'retrying' | 'answered' | 'stopped' | 'failed';
export type AssistantStep = Readonly<{ id: string; title: string; state: 'running' | 'ok' | 'failed' }>;
export type AssistantTurnView = Readonly<{
  state: AssistantTurnState;
  answer: string;
  steps: readonly AssistantStep[];
  approvals: readonly { id: string; title: string; reason: string }[];
  proposals: readonly { id: string; kind: AssistantProposalKind; title: string; mixed: boolean }[];
  error: { code: AssistantErrorCode; message: string } | null;
}>;

/** Folds one turn's events in order. The answer is every text part once. */
export function assistantTurn(events: readonly AssistantEvent[]): AssistantTurnView {
  let state: AssistantTurnState = 'running';
  let answer = '';
  const steps = new Map<string, AssistantStep>();
  const approvals: { id: string; title: string; reason: string }[] = [];
  const proposals: { id: string; kind: AssistantProposalKind; title: string; mixed: boolean }[] = [];
  let error: AssistantTurnView['error'] = null;
  for (const event of events) {
    switch (event.kind) {
      case 'status': if (state === 'running' || state === 'retrying') state = event.data.state; break;
      case 'text.delta': case 'text': answer += event.data.text; if (state === 'retrying') state = 'running'; break;
      case 'step.started': steps.set(event.data.id, { ...event.data, state: 'running' }); break;
      case 'step.finished': {
        const step = steps.get(event.data.id);
        if (step) steps.set(step.id, { ...step, state: event.data.ok ? 'ok' : 'failed' });
        break;
      }
      case 'approval.requested': approvals.push(event.data); break;
      case 'proposal': proposals.push(event.data); break;
      case 'error': error = event.data; break;
      case 'done': state = event.data.state; break;
      default: break;
    }
  }
  return { state, answer, steps: [...steps.values()], approvals, proposals, error };
}

/** A proposal the person opened. It is only shown: they copy it or make the change in the record themselves. */
export type AssistantOpenProposal = Readonly<{ state: 'loading' } | { state: 'unavailable' } | {
  state: 'ready'; text: string | null; facts: readonly (readonly [string, string])[]; caution: string | null;
  record: 'contact' | 'deal' | 'lead' | 'thread'; href: string | null;
}>;

const PROPOSAL: Record<AssistantProposalKind, { what: string; action: string }> = {
  reply_draft: { what: 'Read it here, then copy it into your answer. Nothing is sent.', action: 'Open the draft' },
  follow_up_date: { what: 'Read it here, then set the date in the deal yourself.', action: 'Open the suggestion' },
  stage_move: { what: 'Read it here, then move the deal yourself.', action: 'Open the suggestion' },
  note: { what: 'Read it here, then copy it where you keep notes.', action: 'Open the note' },
};

export type AssistantThreadCard = Readonly<{ id: string; title: string; meta: string }>;

export type AssistantPanelProps = {
  engine: string;
  /** What the agent sees: label and value pairs (project, page, what is shared). */
  sees: readonly (readonly [string, string])[];
  turns: readonly AssistantTurn[];
  suggestions?: readonly string[];
  availability?: 'ready' | 'signed_out' | 'no_access' | 'checking';
  connection?: 'live' | 'reconnecting';
  /** The open thread belongs to another project than the current one. */
  moved?: Readonly<{ threadProject: string; currentProject: string }> | null;
  view?: 'thread' | 'history';
  threads?: readonly AssistantThreadCard[];
  project: string;
  onSend: (text: string, files: readonly File[]) => void;
  onStop: () => void;
  onRetry: () => void;
  onApprove: (id: string) => void;
  onDeny: (id: string) => void;
  /** Without it a proposal is shown and says that it cannot be applied from here yet. */
  onOpenProposal?: (id: string) => void;
  /** What was opened, by proposal id. */
  opened?: Readonly<Record<string, AssistantOpenProposal>>;
  /** Only a host that really sends the files offers them. */
  canAttach?: boolean;
  onHistory: () => void;
  onBack: () => void;
  onNewThread: () => void;
  onOpenThread: (id: string) => void;
  onClose: () => void;
};

const UNAVAILABLE = {
  checking: ['Checking assistant access', 'The assistant is unavailable until this project and account are confirmed.'],
  signed_out: ['The server agent is signed out', 'An administrator signs it in on the server. Your threads are kept.'],
  no_access: ['No assistant access in this project', 'A project owner can grant it. The rest of the CRM works as usual.'],
} as const;

const RECORD = { contact: 'the contact', deal: 'the deal', lead: 'the leads', thread: 'the conversation' } as const;

function Opened({ value, mixed }: { value: AssistantOpenProposal; mixed: boolean }) {
  const warning = useId();
  if (value.state === 'loading') return <p className="crm-meta" role="status">Opening…</p>;
  if (value.state === 'unavailable') return <p className="crm-assistant-error" role="alert">This proposal cannot be opened now. Try again.</p>;
  return (
    <div className="crm-assistant-proposal">
      {value.caution && <p className="crm-assistant-warning">{value.caution}</p>}
      {value.text && <p className="crm-assistant-draft">{value.text}</p>}
      {value.facts.length > 0 && <dl>{value.facts.map(([name, fact]) => <div key={name}><dt>{name}</dt><dd>{fact}</dd></div>)}</dl>}
      {mixed && value.text && <p id={warning} className="crm-assistant-warning">Before you copy: check that no other client is named in this text.</p>}
      <div className="crm-assistant-actions">
        {value.text && <CopyButton aria-describedby={mixed ? warning : undefined} value={value.text} variant="outline" size="default" aria-label={undefined}>Copy the text</CopyButton>}
        {value.href && <Button variant="outline" asChild><a href={value.href}>Open {RECORD[value.record]}</a></Button>}
      </div>
    </div>
  );
}

function Turn({ turn, last, props, onEdit }: {
  turn: AssistantTurn; last: boolean; props: AssistantPanelProps; onEdit: (text: string) => void;
}) {
  const view = assistantTurn(turn.events);
  const writing = view.state === 'running' || view.state === 'retrying';
  return (
    <li className="crm-assistant-turn" data-state={view.state}>
      <div className="crm-assistant-you">
        <span className="crm-meta">You</span>
        <p>{turn.question}</p>
        {turn.files?.length ? <p className="crm-meta">Attached: {turn.files.join(', ')}</p> : null}
      </div>
      {view.steps.length > 0 && (
        <ul className="crm-assistant-steps" aria-label="What it read">
          {view.steps.map(step => (
            <li key={step.id} data-state={step.state}>
              {step.title}<span className="crm-meta"> · {step.state === 'running' ? 'reading' : step.state === 'ok' ? 'done' : 'failed'}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="crm-assistant-answer" aria-busy={writing || undefined}>
        <span className="crm-meta">{writing ? (view.state === 'retrying' ? 'Assistant · waiting, retrying' : 'Assistant · writing') : 'Assistant'}</span>
        {view.answer && <AssistantAnswer text={view.answer} />}
        {view.state === 'stopped' && <p className="crm-meta">Stopped.</p>}
      </div>
      {view.error && <p className="crm-assistant-error" role="alert">{view.error.message}</p>}
      {view.approvals.map(ask => (
        <section key={ask.id} className="crm-assistant-card" aria-label={`The assistant asks to ${ask.title}`}>
          <h3>The assistant asks to {ask.title}</h3>
          <p className="crm-meta">{ask.reason}</p>
          {last && !writing && (
            <div className="crm-assistant-actions">
              <Button onClick={() => props.onApprove(ask.id)}>Allow once</Button>
              <Button variant="outline" onClick={() => props.onDeny(ask.id)}>Deny</Button>
            </div>
          )}
        </section>
      ))}
      {view.proposals.map(proposal => (
        <section key={proposal.id} className="crm-assistant-card" aria-label={`Proposal: ${proposal.title}`}>
          <span className="crm-meta">Proposal</span>
          <h3>{proposal.title}</h3>
          {proposal.mixed && <p className="crm-assistant-warning">This conversation also read another client&apos;s records. Check that nothing of theirs is in it.</p>}
          <p className="crm-meta">{props.onOpenProposal ? PROPOSAL[proposal.kind].what : 'It cannot be applied from here yet. Nothing was changed.'}</p>
          {props.onOpenProposal && props.opened?.[proposal.id]?.state !== 'ready' && (
            <Button variant="outline" disabled={props.opened?.[proposal.id]?.state === 'loading'}
              onClick={() => props.onOpenProposal?.(proposal.id)}>{PROPOSAL[proposal.kind].action}</Button>
          )}
          {props.opened?.[proposal.id] && <Opened value={props.opened[proposal.id]!} mixed={proposal.mixed} />}
        </section>
      ))}
      {last && (view.state === 'stopped' || view.state === 'failed') && (
        <div className="crm-assistant-actions">
          <Button variant="outline" onClick={props.onRetry}>Retry</Button>
          <Button variant="ghost" onClick={() => onEdit(turn.question)}>Edit the question</Button>
        </div>
      )}
    </li>
  );
}

export function AssistantPanel(props: AssistantPanelProps) {
  const { turns, availability = 'ready', connection = 'live', moved = null, view = 'thread' } = props;
  const headingId = useId();
  const messageId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const [text, setText] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const last = turns.at(-1);
  const running = last ? ['running', 'retrying'].includes(assistantTurn(last.events).state) : false;
  const ready = availability === 'ready' && !moved;

  useEffect(() => heading.current?.focus(), [view]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') props.onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [props.onClose]);

  // Follow the answer while the person is at its end; somebody who scrolled up to read stays there.
  const panel = useRef<HTMLElement>(null);
  const following = useRef(true);
  const scroller = () => panel.current?.closest<HTMLElement>('.crm-assistant-dock') ?? panel.current;
  useEffect(() => {
    const box = scroller();
    if (!box) return undefined;
    const onScroll = () => { following.current = box.scrollHeight - box.scrollTop - box.clientHeight < 80; };
    box.addEventListener('scroll', onScroll, { passive: true });
    return () => box.removeEventListener('scroll', onScroll);
  }, [view]);
  useLayoutEffect(() => {
    const box = scroller();
    if (box && turns.length && following.current) box.scrollTop = box.scrollHeight;
  }, [turns]);

  const send = (event: FormEvent) => {
    event.preventDefault();
    if (!text.trim() || running || !ready) return;
    following.current = true;
    props.onSend(text.trim(), files);
    setText('');
    setFiles([]);
  };

  const top = (
    <div className="crm-assistant-top">
      {view === 'history' && (
        <Button variant="ghost" size="sm" onClick={props.onBack}><ArrowLeft aria-hidden="true" />Back to the thread</Button>
      )}
      <div className="crm-assistant-tools">
        {view === 'thread' && <Button variant="ghost" size="sm" onClick={props.onHistory}><History aria-hidden="true" />History</Button>}
        <Button variant="ghost" size="sm" onClick={props.onNewThread}><Plus aria-hidden="true" />New</Button>
        <Button variant="ghost" size="sm" aria-label="Close the assistant" aria-keyshortcuts="Escape" onClick={props.onClose}>
          <X aria-hidden="true" />
        </Button>
      </div>
    </div>
  );

  if (view === 'history') {
    return (
      <aside className="crm-assistant" aria-labelledby={headingId}>
        {top}
        <h2 id={headingId} ref={heading} tabIndex={-1}>Threads</h2>
        <p className="crm-meta">{props.project} · only you see these</p>
        <ul className="crm-assistant-threads">
          {(props.threads ?? []).map(thread => (
            <li key={thread.id}>
              <Button variant="ghost" type="button" onClick={() => props.onOpenThread(thread.id)}>
                <strong>{thread.title}</strong><span className="crm-meta">{thread.meta}</span>
              </Button>
            </li>
          ))}
        </ul>
        <p className="crm-meta">A thread stays in its project.</p>
      </aside>
    );
  }

  return (
    <aside ref={panel} className="crm-assistant" aria-labelledby={headingId}>
      {top}
      <h2 id={headingId} ref={heading} tabIndex={-1}>Assistant</h2>
      <p className="crm-meta">{props.engine} on the server</p>
      <dl className="crm-assistant-sees" aria-label="Agent sees">
        {props.sees.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
      {connection === 'reconnecting' && (
        <p className="crm-assistant-notice" role="status">Connection lost · reconnecting. The answer continues from where it stopped.</p>
      )}
      {moved && (
        <section className="crm-assistant-card" aria-label="Project changed">
          <h3>This thread belongs to {moved.threadProject}</h3>
          <p className="crm-meta">You are now in {moved.currentProject}. The assistant does not carry {moved.threadProject}&apos;s records into it.</p>
          <Button onClick={props.onNewThread}>Start a thread in {moved.currentProject}</Button>
        </section>
      )}
      {availability !== 'ready' && (
        <section className="crm-assistant-card" aria-label="Not available">
          <h3>{UNAVAILABLE[availability][0]}</h3>
          <p className="crm-meta">{UNAVAILABLE[availability][1]}</p>
        </section>
      )}
      {turns.length === 0 && ready && props.suggestions?.length ? (
        <ul className="crm-assistant-suggestions" aria-label="Ask about this project">
          {props.suggestions.map(suggestion => (
            <li key={suggestion}><Button variant="ghost" type="button" onClick={() => setText(suggestion)}>{suggestion}</Button></li>
          ))}
        </ul>
      ) : null}
      {turns.length > 0 && (
        <div role="log" aria-live="polite" aria-label="Conversation">
          <ol className="crm-assistant-log">
            {turns.map(turn => <Turn key={turn.id} turn={turn} last={turn === last} props={props} onEdit={setText} />)}
          </ol>
        </div>
      )}
      <form className="crm-assistant-composer" onSubmit={send}>
        <label htmlFor={messageId}>Message</label>
        <textarea id={messageId} value={text} rows={3} disabled={!ready}
          placeholder={ready ? `Ask about ${props.project}` : 'The assistant cannot answer right now'}
          onChange={event => setText(event.target.value)}
          onKeyDown={event => { if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) send(event); }} />
        <div className="crm-assistant-actions">
          {props.canAttach ? (
            <label className="crm-assistant-attach">
              <Paperclip aria-hidden="true" /><span>Attach</span>
              <input type="file" multiple accept="image/*,application/pdf,text/plain" disabled={!ready}
                onChange={event => setFiles([...(event.target.files ?? [])])} />
            </label>
          ) : <span />}
          {running
            ? <Button type="button" onClick={props.onStop}>Stop</Button>
            : <Button type="submit" disabled={!ready || !text.trim()} aria-keyshortcuts="Meta+Enter">Send</Button>}
        </div>
        {files.length > 0 && <p className="crm-meta">Attached: {files.map(file => file.name).join(', ')}</p>}
      </form>
      <p className="crm-meta">It can read and prepare. It cannot send, change a record or reach another project.</p>
    </aside>
  );
}

/** Opens the panel from any page: the button, or ⌘J / Ctrl+J. */
export function AssistantLauncher({ onOpen }: { onOpen: () => void }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'j') {
        event.preventDefault();
        onOpen();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onOpen]);
  return <Button className="crm-assistant-launcher" variant="outline" onClick={onOpen} aria-keyshortcuts="Meta+J">Ask the assistant</Button>;
}
