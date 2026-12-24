'use client';

/** PURE read-only presentation, no authentication or network provider.
 * Product Web host must supply an independently Django-granted scoped state.
 */
import { Button } from '@djangocfg/ui-core';
import type { AssistantAccess } from '../_lib/api/generated/models/assistantAccess.zod';
import type { AssistantThreadCard } from '../_lib/api/generated/models/assistantThreadCard.zod';
import type { AssistantThread } from '../_lib/api/generated/models/assistantThread.zod';

export type AssistantHistoryViewState =
  | { state: 'loading' | 'denied' | 'unavailable' }
  | {
    state: 'ready';
    access: AssistantAccess;
    threads: readonly AssistantThreadCard[];
    selected: AssistantThread | null;
    selectedState: 'none' | 'loading' | 'unavailable' | 'ready';
    checkingEvents: boolean;
    eventNotice: string | null;
  };

export type AssistantHistoryViewProps = {
  projectName: string;
  view: AssistantHistoryViewState;
  onOpenThread?: (id: string) => void;
  onRefresh?: () => void;
  onCheckEvents?: (runId: string, after: number) => void;
};

/** Human-visible text comes only from current, authenticated, projected runs. */
function runText(run: AssistantThread['runs'][number]): string {
  return run.events
    .filter(event => event.kind === 'text.delta' || event.kind === 'text')
    .map(event => typeof event.data.text === 'string' ? event.data.text : '')
    .join('')
    .slice(0, 8000);
}

/** Pure presentational candidate. Synthetic Storybook gets only fake history. */
export function AssistantHistoryView({ projectName, view, onOpenThread, onRefresh, onCheckEvents }:
  AssistantHistoryViewProps) {
  const stateText = {
    loading: 'Checking current assistant access and history…',
    denied: 'Assistant history is not available to this account in this project.',
    unavailable: 'Assistant history is currently unavailable.',
  };

  if (view.state !== 'ready') {
    return (
      <section className="crm-sales-page" aria-label="Assistant history">
        <header className="crm-page-head"><h1>Assistant history</h1>
          <p className="crm-meta">{projectName} · Read-only</p>
        </header>
        <div className="crm-coverage">
          <p role="status">{stateText[view.state]}</p>
          {view.state === 'unavailable' && onRefresh &&
            <Button type="button" variant="outline" onClick={onRefresh}>Recheck access</Button>}
        </div>
      </section>
    );
  }

  return (
    <section className="crm-sales-page" aria-label="Assistant history">
      <header className="crm-page-head">
        <h1>Assistant history</h1>
        <p className="crm-meta">{projectName} · Read-only. AI prompts and approvals are not enabled.</p>
      </header>
      <div className="crm-sales-columns">
        <section className="crm-coverage crm-sales-stack" aria-label="My assistant threads">
          <h2>My threads</h2>
          {view.access.runner === 'unavailable' &&
            <p className="crm-meta" role="status">The AI runner is unavailable. Saved history can still be read.</p>}
          {view.threads.length === 0 && <p>There are no saved assistant threads here.</p>}
          {view.threads.length > 0 &&
            <ul className="crm-assistant-threads">
              {view.threads.map(t => (
                <li key={t.id}>
                  <Button type="button" variant="outline" disabled={!onOpenThread}
                    aria-current={view.selected?.id === t.id ? 'true' : undefined}
                    onClick={() => onOpenThread?.(t.id)}>
                    <strong>{t.title}</strong>
                    <span className="crm-meta">{t.active ? 'Answer in progress' : 'Saved thread'}</span>
                  </Button>
                </li>
              ))}
            </ul>}
          {onRefresh && <Button type="button" variant="outline" onClick={onRefresh}>Recheck history</Button>}
        </section>
        <section className="crm-coverage crm-sales-stack" aria-label="Selected assistant thread">
          {view.selectedState === 'none' && <p>Select a saved thread to read its history.</p>}
          {view.selectedState === 'loading' && <p role="status">Checking access to this thread…</p>}
          {view.selectedState === 'unavailable' && <p role="status">This thread is no longer available.</p>}
          {view.selectedState === 'ready' && view.selected && (
            <>
              <h2>{view.selected.title}</h2>
              {view.selected.runs.length === 0 && <p>No messages have been recorded.</p>}
              <ol className="crm-assistant-log" aria-label="Recorded answers">
                {view.selected.runs.map(run => (
                  <li className="crm-assistant-turn" key={run.id}>
                    <div className="crm-assistant-you"><strong>Question</strong>
                      <p className="whitespace-pre-wrap break-words">{run.question || 'Continue after approval'}</p>
                    </div>
                    <div className="crm-assistant-answer"><strong>Saved answer</strong>
                      <p className="whitespace-pre-wrap break-words">{runText(run) || 'No answer text recorded yet.'}</p>
                    </div>
                    <p className="crm-meta">Run status: {run.state}</p>
                    {onCheckEvents && run.state === 'running' &&
                      <Button type="button" variant="outline" disabled={view.checkingEvents}
                        onClick={() => onCheckEvents(run.id, run.lastSeq)}>
                        Check latest events
                      </Button>}
                  </li>
                ))}
              </ol>
              {view.checkingEvents && <p role="status">Checking current event log…</p>}
              {view.eventNotice && <p role="status">{view.eventNotice}</p>}
            </>
          )}
        </section>
      </div>
    </section>
  );
}
