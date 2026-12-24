import { useEffect, useState } from 'react';
import { Button } from '@djangocfg/ui-core/components';
import { ArrowUp, ChevronDown, Pencil, RotateCw, Sparkles } from 'lucide-react';
import { emailChannel, reviewKeyHint, type Channel } from './channels';
import { Composer } from './composer';
import { DRAFT_TONES, type DraftSuggestions, type DraftTone, type ReplyDockState } from './model';
import './styles.css';

// The reply, written inside the conversation: pinned under the
// thread like a messenger's input, never a dialog. Writing never sends: Review turns the dock, in place, into the exact
// envelope and body, and only Send there sends (the server's review ticket and confirm stay the gate). The component
// never fetches; the host owns the draft (server revisions) and passes it back.

/** The host verifies the envelope and supplies a deadline. No delivery is scheduled by this view. */
export type DeliveryReview =
  | { state: 'blocked'; reason: string }
  | { state: 'ready'; recipients?: { all: boolean; toggle: () => void }; schedule?: { label: string; confirm: () => void } }
  | { state: 'queued'; seconds: number; onUndo: () => void }
  | { state: 'scheduled'; when: string; onUndo: () => void }
  | { state: 'failed' | 'sent' };

export type ReplyDockProps = {
  delivery?: DeliveryReview;
  state: ReplyDockState;
  channel?: Channel;
  onOpen?: () => void;
  /** `body`: exactly what is sent; `source`: the editor's own text, kept with the draft. */
  onChange?: (body: string, source: string) => void;
  /** Folds the open composer; the draft stays. */
  onFold?: () => void;
  onReview?: () => void;
  onEdit?: () => void;
  onSend?: () => void;
  /** The draft changed elsewhere: take that version. */
  onReload?: () => void;
  /** Put a prepared tone in the composer. */
  onTone?: (tone: DraftTone) => void;
  /** Ask Claude to rewrite the draft by these words ("shorter", "add the brochure"). */
  onRevise?: (instruction: string) => void;
};

/** Send ignores presses for this long after Review appears, so a double press on Review never sends. */
export const SEND_GUARD_MS = 400;

export function ReplyDock({ state, delivery, channel = emailChannel, onOpen, onChange, onFold, onReview, onEdit, onSend, onReload, onTone, onRevise }: ReplyDockProps) {
  if (state.state === 'off') {
    return <div className="cv-dock" data-state="off"><p className="cv-dock-off" role={state.reason ? 'status' : undefined}>
      {state.reason ?? `Replies are off for this ${channel.id === 'email' ? 'mailbox' : 'channel'}.`}
      {state.reason && onOpen ? <Button variant="link" className="h-auto px-1" onClick={onOpen}>Try again</Button> : null}
    </p></div>;
  }
  if (state.state === 'rest') {
    return (
      <div className="cv-dock" data-state="rest">
        <Button variant="outline" elevated={false} className="cv-dock-rest h-auto min-h-11 whitespace-normal" onClick={onOpen} disabled={!onOpen}>
          {state.ready ? <Sparkles aria-hidden /> : null}
          {state.opening ? 'Opening…' : state.ready ? `Draft ready · reply to ${state.to}…` : `Reply to ${state.to}…`}
        </Button>
      </div>
    );
  }
  if (state.state === 'review') return <Review key={delivery ? state.version + '-' + delivery.state : undefined} state={state} delivery={delivery} channel={channel} onEdit={onEdit} onSend={onSend} />;
  return <Writing state={state} channel={channel} onChange={onChange} onFold={onFold} onReview={onReview} onReload={onReload} onTone={onTone} onRevise={onRevise} />;
}

function Writing({ state, channel, onChange, onFold, onReview, onReload, onTone, onRevise }: {
  state: Extract<ReplyDockState, { state: 'writing' }>; channel: Channel;
} & Pick<ReplyDockProps, 'onChange' | 'onFold' | 'onReview' | 'onReload' | 'onTone' | 'onRevise'>) {
  const { draft } = state;
  // Both the button and the keyboard shortcut must review the same finished text.
  const blocked = state.saved === 'saving' || state.saved === 'changed' ||
    state.suggestions?.revising || Boolean(state.suggestions && draft.body.includes('[MISSING:'));
  const saved = state.saved === 'saving' ? 'Saving…'
    : state.saved === 'saved' ? `Saved${state.version ? ` · version ${state.version}` : ''}` : null;
  return (
    <div className="cv-dock" data-state="writing">
      <div className="cv-dock-envelope">
        <span><span className="text-muted-foreground">To </span>{draft.to}</span>
        {onFold ? (
          <Button variant="ghost" size="icon" elevated={false} aria-label="Fold the reply" title="Fold (Esc)" onClick={onFold}>
            <ChevronDown aria-hidden />
          </Button>
        ) : null}
      </div>
      <Composer
        channel={channel}
        source={draft.source ?? draft.body}
        body={draft.body}
        onChange={onChange}
        onReview={blocked ? undefined : onReview}
        onFold={onFold}
        label={`Reply to ${draft.to}`}
        disabled={state.suggestions?.revising}
      />
      {state.suggestions ? <Suggestions suggestions={state.suggestions} body={draft.body} onTone={onTone} onRevise={onRevise} /> : null}
      <div className="cv-dock-actions">
        {state.saved === 'changed' ? (
          <span className="cv-dock-note" role="status">
            Changed elsewhere.
            {onReload ? <Button variant="link" className="h-auto px-1" onClick={onReload}><RotateCw aria-hidden />Reload</Button> : null}
          </span>
        ) : (
          <span className="cv-dock-note" role="status">{state.failed ? 'No answer. Nothing was sent and your text is here. Try again.' : saved ?? 'Nothing is sent until you review it.'}</span>
        )}
        {onReview ? (
          <Button onClick={onReview} disabled={!draft.body.trim() || blocked} title={`Review (${reviewKeyHint(channel)})`}>
            Review
          </Button>
        ) : null}
      </div>
    </div>
  );
}

const TONE_NAMES: Record<DraftTone, string> = { short: 'Short', standard: 'Standard', warm: 'Warm' };
const MISSING = /\[MISSING:[^\]]{1,200}\]/g;

/** The prepared drafts beside the composer: three tones, what a person still has to fill in, and Claude's rewrite. */
function Suggestions({ suggestions, body, onTone, onRevise }: {
  suggestions: DraftSuggestions; body: string;
} & Pick<ReplyDockProps, 'onTone' | 'onRevise'>) {
  const [instruction, setInstruction] = useState('');
  const { tones, tone, inMailbox, revising, reviseFailed } = suggestions;
  const missing = body.match(MISSING) ?? [];
  const withheld = DRAFT_TONES.filter((t) => tones[t].withheld);
  const ask = () => {
    const words = instruction.trim();
    if (!words || !onRevise) return;
    onRevise(words);
    setInstruction('');
  };
  return (
    <div className="cv-drafts">
      <div className="cv-drafts-tones" role="group" aria-label="Prepared drafts">
        {DRAFT_TONES.map((t) => (
          <Button key={t} size="sm" elevated={false} variant={t === tone ? 'secondary' : 'ghost'}
            aria-pressed={t === tone} disabled={!onTone || tones[t].withheld || revising}
            title={tones[t].withheld ? 'It named money terms; write that part yourself' : undefined}
            onClick={() => onTone?.(t)}>
            {TONE_NAMES[t]}
          </Button>
        ))}
        {inMailbox ? <span className="cv-drafts-note">Standard also waits in the mailbox's Drafts</span> : null}
      </div>
      {withheld.length ? (
        <p className="cv-drafts-note" role="note">
          {withheld.map((t) => TONE_NAMES[t]).join(' and ')} named money terms, so {withheld.length === 1 ? 'it is' : 'they are'} not shown. Write that part yourself.
        </p>
      ) : null}
      {missing.length ? (
        <p className="cv-drafts-missing" role="note">
          {missing.length === 1 ? 'One fact to fill in' : `${missing.length} facts to fill in`}: {missing.map((m) => m.slice(10, -1).trim()).join('; ')}.
        </p>
      ) : null}
      {onRevise ? (
        <form className="cv-drafts-revise" onSubmit={(event) => { event.preventDefault(); ask(); }}>
          <input aria-label="Tell Claude how to change the draft" placeholder="Tell Claude how to change it: shorter, add the brochure…"
            value={instruction} maxLength={500} disabled={revising} onChange={(event) => setInstruction(event.target.value)} />
          <Button type="submit" size="sm" variant="ghost" elevated={false} disabled={revising || !instruction.trim()}>
            <Sparkles aria-hidden />{revising ? 'Rewriting…' : 'Rewrite'}
          </Button>
        </form>
      ) : null}
      {reviseFailed ? <p className="cv-drafts-note" role="status">That rewrite did not work; the draft is unchanged.</p> : null}
    </div>
  );
}

function Review({ state, delivery, channel, onEdit, onSend }: {
  delivery?: DeliveryReview;
  state: Extract<ReplyDockState, { state: 'review' }>; channel: Channel;
} & Pick<ReplyDockProps, 'onEdit' | 'onSend'>) {
  const [armed, setArmed] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setArmed(true), SEND_GUARD_MS);
    return () => clearTimeout(timer);
  }, []);
  const { draft } = state;
  return (
    <section className="cv-dock" data-state="review" aria-label="Review reply">
      <dl className="cv-dock-review">
        <dt>From</dt><dd>{draft.from}</dd>
        <dt>To</dt><dd>{draft.to}</dd>
        {channel.subject && draft.subject ? <><dt>Subject</dt><dd>{draft.subject}</dd></> : null}
      </dl>
      <div className="cv-dock-exact">{draft.body}</div>
      {delivery && delivery.state !== 'ready' ? (
        <div className="cv-dock-actions">
          <span role="status" aria-live={delivery.state === 'queued' ? 'off' : 'polite'} className="cv-dock-note">
            {delivery.state === 'blocked' ? delivery.reason
              : delivery.state === 'queued' ? `Sending in ${delivery.seconds} s`
              : delivery.state === 'scheduled' ? `Scheduled for ${delivery.when}`
              : delivery.state === 'failed' ? 'Not sent. Your draft is saved.' : 'Sent'}
          </span>
          {delivery.state === 'queued' || delivery.state === 'scheduled'
            ? <Button variant="outline" onClick={delivery.onUndo}>Undo</Button> : null}
          {delivery.state === 'failed' && onEdit ? <Button onClick={onEdit}>Review again</Button> : null}
        </div>
      ) : (
        <div className="cv-dock-actions">
          {delivery?.recipients && <Button variant="outline" disabled={state.sending} onClick={delivery.recipients.toggle}>{delivery.recipients.all ? 'Reply to sender only' : 'Reply all'}</Button>}
          {delivery?.schedule && <Button variant="outline" disabled={state.sending || !armed} onClick={delivery.schedule.confirm}>{delivery.schedule.label}</Button>}
          <span className="cv-dock-note" role={state.unsure ? 'status' : undefined}>{state.unsure ? 'No answer yet, so it may be on its way. Send asks again and never sends twice.' : <>Version {state.version} · {!onSend ? 'Review only. Sending is off.' : delivery ? 'Check all recipients before confirming.' : 'exactly this is sent, nothing before you press Send.'}</>}</span>
          {onEdit ? <Button variant="ghost" elevated={false} onClick={onEdit} disabled={state.sending}><Pencil aria-hidden />Edit</Button> : null}
          {onSend ? (
            <Button onClick={() => { if (armed) onSend(); }} disabled={state.sending} aria-disabled={!armed || undefined}>
              <ArrowUp aria-hidden />{state.sending ? 'Sending…' : 'Send'}
            </Button>
          ) : null}
        </div>
      )}
    </section>
  );
}
