import { useId } from 'react';
import { Button, Item, ItemContent, ItemGroup, Status } from '@djangocfg/ui-core';

type LeadRow = {
  key: string;
  title: string;
  received_at: string | null;
  owner_present: boolean;
  next_step_present: boolean;
};

type Cohort = {
  total: number;
  remaining: number;
  rows: readonly LeadRow[];
};

export type LeadQueueSourceState =
  | {
      state: 'ready' | 'empty';
      observed_at: string;
      in_progress: Cohort;
      new: Cohort;
      excluded: number;
    }
  | {
      state: 'incomplete' | 'unavailable' | 'schema_mismatch' | 'throttled';
    };

export type LeadQueueState = LeadQueueSourceState | { state: 'loading' | 'signed_out' | 'denied' };

export type LeadQueueProps = {
  queue: LeadQueueState;
  example?: boolean;
  onRetry?: () => void;
};

const dateFormat = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
});
const timeFormat = new Intl.DateTimeFormat('en-GB', {
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: 'UTC',
});

const messages = {
  loading: ['Checking the queue', 'Current lead coverage is being checked.'],
  signed_out: ['Sign in required', 'Sign in to open the lead queue for your current scope.'],
  denied: ['Lead access unavailable', 'The selected lead queue cannot be opened.'],
  incomplete: ['Queue coverage incomplete', 'No current list or total can be confirmed.'],
  unavailable: ['Queue unavailable', 'A current lead observation is unavailable.'],
  schema_mismatch: ['Source fields changed', 'Queue coverage cannot be verified until the source is checked.'],
  throttled: ['Source temporarily busy', 'A current lead observation could not be confirmed.'],
} as const;

function receivedCalendarDate(value: string | null) {
  if (!value || Number.isNaN(Date.parse(value))) return null;
  // Received belongs to the source calendar, even when its UTC instant falls on another day.
  const day = value.slice(0, 10);
  const date = new Date(day);
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === day ? date : null;
}

function LeadCohort({ heading, cohort }: { heading: string; cohort: Cohort }) {
  const id = useId();

  return (
    <section aria-labelledby={id}>
      <header className="crm-cohort-head">
        <h2 id={id}>{heading} · {cohort.total}</h2>
        <p className="crm-meta">
          {cohort.rows.length ? `Showing ${cohort.rows.length} oldest · ${cohort.remaining} more` : 'No open records in this group.'}
        </p>
      </header>
      {cohort.rows.length > 0 && (
        <ItemGroup className="crm-lead-list" aria-labelledby={id}>
          {cohort.rows.map(row => {
            const title = row.title.trim() || 'Untitled lead';
            const received = receivedCalendarDate(row.received_at);
            return (
              <Item key={row.key} role="listitem" className="crm-lead-row">
                <ItemContent className="crm-lead-record">
                  <strong>{title}</strong>
                  <p className="crm-meta">
                    {received
                      ? <>Received <time dateTime={row.received_at ?? undefined}>{dateFormat.format(received)}</time></>
                      : 'Received date unavailable'}
                  </p>
                </ItemContent>
                <div className="crm-lead-work">
                  <span>{row.owner_present ? 'Owner recorded' : 'Owner not set'}</span>
                  <span>{row.next_step_present ? 'Next step recorded' : 'Next step not set'}</span>
                </div>
              </Item>
            );
          })}
        </ItemGroup>
      )}
    </section>
  );
}

function CurrentQueue({ queue }: { queue: Extract<LeadQueueState, { state: 'ready' | 'empty' }> }) {
  const id = useId();
  const observed = new Date(queue.observed_at);
  return (
    <>
      <section className="crm-coverage" aria-labelledby={`${id}-coverage`}>
        <h2 id={`${id}-coverage`}>Queue coverage</h2>
        <div className="crm-coverage-grid">
          <div>
            <strong>Current open records</strong>
            <p className="crm-meta">
              Checked <time dateTime={queue.observed_at}>{dateFormat.format(observed)}, {timeFormat.format(observed)} UTC</time> · oldest first
            </p>
          </div>
          <div>
            <strong>Correspondence</strong>
            <p className="crm-meta">Correspondence has not been checked.</p>
          </div>
        </div>
      </section>
      <LeadCohort heading="In progress" cohort={queue.in_progress} />
      <LeadCohort heading="New" cohort={queue.new} />
      <section className="crm-about" aria-labelledby={`${id}-about`}>
        <h2 id={`${id}-about`}>Other records</h2>
        <p className="crm-meta">{queue.excluded} excluded from open work.</p>
      </section>
    </>
  );
}

export function LeadQueue({ queue, example = false, onRetry }: LeadQueueProps) {
  const id = useId();

  return (
    <>
      <header className="crm-page-head">
        <div>
          <h1>Leads</h1>
          <p className="crm-meta">{queue.state === 'denied' ? 'Access unavailable' : 'Open work'}</p>
        </div>
        {example && <span className="crm-example">Example data</span>}
      </header>
      <div className="crm-lead-stack">
        {queue.state === 'ready' || queue.state === 'empty' ? <CurrentQueue queue={queue} /> : (
          <section className="crm-coverage" aria-labelledby={id}>
            <h2 id={id}>{messages[queue.state][0]}</h2>
            <Status role="status" className="crm-queue-status">
              {messages[queue.state][1]}
            </Status>
            {onRetry && ['incomplete', 'unavailable', 'throttled'].includes(queue.state) && (
              <Button onClick={onRetry} type="button" variant="outline">Retry</Button>
            )}
          </section>
        )}
      </div>
    </>
  );
}
