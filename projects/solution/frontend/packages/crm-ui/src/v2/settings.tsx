import { Button } from '@djangocfg/ui-core/components';
import { RowButton } from './controls';
import type { ReactNode } from 'react';
import { History, Inbox, ListOrdered, ListTree, Mail, Send, Users, Workflow } from 'lucide-react';
import { changeByline, ChoicesPane, SchemaChangesPane, SourcesPane, StagesPane, type SchemaState } from './schema-view';
import { SchemePane } from './scheme';
import { Monogram, V2Shell, initialsOf, type V2PhoneView, PhoneBack, useV2Labels } from './shell';
import { ToolbarTitle } from '@djangocfg/ui-core/components';

// CRM V2 Settings in the macOS System Settings rhythm: sections in the list, one pane on the right.
// Secrets are never shown; a status is a dot plus its word; no fake green state.

export type SettingsPane = 'mailbox' | 'team' | 'sending' | 'scheme' | 'stages' | 'choices' | 'sources' | 'changes';

/** `unknown`: the host could not read the mailbox state; nothing is claimed. */
export type MailboxState = 'connected' | 'attention' | 'absent' | 'unknown';
export type MailboxSettings = Readonly<{
  state: MailboxState;
  /** The connected address, or null when absent. */
  address: string | null;
  provider: string;
  read: 'allowed' | 'not_allowed' | 'unknown';
  send: 'allowed' | 'not_allowed' | 'unknown';
  /** Host text, e.g. "Checked 2 min ago"; absent when the host has no check time. */
  checked?: string;
  /** Why attention is needed, in plain words. */
  reason?: string;
}>;

export type TeamMember = Readonly<{ id: string; name: string; email: string; role: string; pending?: boolean }>;

export type SendingSettings = Readonly<{
  /** Human review before every send; fixed on in this product. */
  review: 'always';
  automatic: 'off';
  /** `open`: reviewed replies may be sent; `stopped`: nothing is sent. */
  sending: 'open' | 'stopped';
}>;

// Workspace reads are one row per route. Addresses can be absent or shared by
// several routes, and an open route need not grant this viewer permission to send.
export type MailRoutes =
  | Readonly<{ state: 'loading' | 'denied' | 'unavailable' }>
  | Readonly<{
      state: 'ready';
      truncated: boolean;
      mailboxes: readonly Readonly<{
        provider: string; address: string | null; read: boolean; send: boolean; sending: 'open' | 'stopped';
      }>[];
    }>;

type SingleMailbox = {
  mailbox: MailboxSettings;
  sending: SendingSettings;
  onReconnect?: () => void;
  onStopSending?: () => void;
  onResumeSending?: () => void;
};

// A viewer read says nothing about the size or roles of the workspace team.
type TeamContent =
  | { team: readonly TeamMember[]; viewer?: never }
  | { viewer: Readonly<{ name: string | null; email: string | null }> | undefined; team?: never };

export type SettingsDeskProps = TeamContent & {
  pane: SettingsPane;
  phoneView?: V2PhoneView;
  onPane?: (pane: SettingsPane) => void;
  onBack?: () => void;
  /**
   * Stages, field choices, lead sources and their changes: shown only with the host's schema read, always read only;
   * an agent changes them through `configure`. `ownerName` names the owner on owner-only stages ("Casey").
   */
  schema?: SchemaState;
  ownerName?: string;
} & (SingleMailbox | { routes: MailRoutes; onRetry?: () => void; muted?: MutedSenders });

/** Senders whose mail needs no answer in this project. */
export type MutedSenders = Readonly<{
  rows: readonly Readonly<{ id: string; address: string; since: string }>[];
  truncated?: boolean;
  pending?: string;
  message?: string;
  onUnmute: (id: string) => void;
}>;

const paneLabel: Record<SettingsPane, string> = { mailbox: 'Mailbox', team: 'Team', sending: 'Sending', scheme: 'How it works', stages: 'Stages', choices: 'Field choices', sources: 'Lead sources', changes: 'Changes' };
const paneIcon: Record<SettingsPane, ReactNode> = {
  mailbox: <Mail aria-hidden size={16} />,
  team: <Users aria-hidden size={16} />,
  sending: <Send aria-hidden size={16} />,
  scheme: <Workflow aria-hidden size={16} />,
  stages: <ListOrdered aria-hidden size={16} />,
  choices: <ListTree aria-hidden size={16} />,
  sources: <Inbox aria-hidden size={16} />,
  changes: <History aria-hidden size={16} />,
};
const mailboxWord: Record<MailboxState, string> = {
  connected: 'Connected', attention: 'Needs attention', absent: 'Not connected', unknown: 'Not checked yet',
};
const grantWord = { allowed: 'Allowed', not_allowed: 'Not allowed', unknown: 'Not checked yet' } as const;

export function SettingsDesk(props: SettingsDeskProps) {
  const labels = useV2Labels();
  const { pane, phoneView = 'detail' } = props;
  const routes = 'routes' in props ? props.routes : undefined;
  const routeCount = routes?.state === 'ready'
    ? `${routes.mailboxes.length}${routes.truncated ? '+' : ''} ${routes.mailboxes.length === 1 && !routes.truncated ? 'route' : 'routes'}`
    : 'Not read';
  const paneLine: Record<SettingsPane, string> = {
    mailbox: 'routes' in props ? routeCount : mailboxWord[props.mailbox.state],
    team: routes && routes.state !== 'ready' ? 'Not read'
      : !props.team ? 'Your account' : `${props.team.length} ${props.team.length === 1 ? 'member' : 'members'}`,
    sending: 'routes' in props ? 'By mailbox' : props.sending.sending === 'open' ? 'Review before every send' : 'Stopped',
    scheme: props.schema?.state === 'ready' ? 'From a lead to a result' : 'Not read',
    stages: props.schema?.state === 'ready' ? `${props.schema.pipelines.length} ${props.schema.pipelines.length === 1 ? 'pipeline' : 'pipelines'}` : 'Not read',
    choices: props.schema?.state === 'ready' ? props.schema.fields.map((field) => field.label).join(', ') || 'No choices yet' : 'Not read',
    sources: props.schema?.state === 'ready' && props.schema.sources
      ? (props.schema.sources.length ? `${props.schema.sources.filter(source => source.enabled).length} of ${props.schema.sources.length} enabled` : 'No sources yet')
      : 'Not read',
    changes: props.schema?.state === 'ready' ? (props.schema.changes[0] ? `Last: ${changeByline(props.schema.changes[0])}` : 'None yet') : 'Not read',
  };
  const panes = (Object.keys(paneLabel) as SettingsPane[]).filter((key) => {
    if (key === 'mailbox' || key === 'sending' || key === 'team') return true;
    if (!props.schema) return false;
    return key !== 'sources' || props.schema.state !== 'ready' || !!props.schema.sources;
  });
  return (
    <V2Shell
      layout="records"
      phoneView={phoneView}
    >
      <section className="v2-list v2-pane" aria-label="Settings">
        <header className="v2-list-head v2-records-head">
          <PhoneBack onBack={props.onBack} label={labels.menu} />
          <ToolbarTitle title={labels.sections.settings} />
        </header>
        <ul className="v2-rows v2-pane-scroll">
          {panes.map((key) => (
            <li key={key}>
              <RowButton selected={key === pane} onClick={() => props.onPane?.(key)} className="v2-settings-row grid-cols-[30px_1fr] items-center gap-3">
                <span className="v2-settings-icon" data-pane={key}>{paneIcon[key]}</span>
                <span className="min-w-0">
                  <strong>{paneLabel[key]}</strong>
                  <span className="v2-row-preview block">{paneLine[key]}</span>
                </span>
              </RowButton>
            </li>
          ))}
        </ul>
      </section>

      <article className="v2-reader" aria-label={paneLabel[pane]}>
        <div className="v2-toolbar v2-toolbar-plain">
          <PhoneBack onBack={props.onBack} label="Settings" />
        </div>
        <div className="v2-record">
          {pane === 'mailbox' || pane === 'sending' || pane === 'team'
            ? <MailPane {...props} />
            : !props.schema ? <p role="status">Settings unavailable.</p>
            : pane === 'scheme' ? <SchemePane schema={props.schema} />
            : pane === 'stages' ? <StagesPane schema={props.schema} ownerName={props.ownerName} />
            : pane === 'choices' ? <ChoicesPane schema={props.schema} />
            : pane === 'sources' ? <SourcesPane schema={props.schema} />
            : <SchemaChangesPane schema={props.schema} />}
        </div>
      </article>
    </V2Shell>
  );
}

function MailPane(props: SettingsDeskProps) {
  if (!('routes' in props)) {
    if (props.pane === 'team') return <TeamPane {...props} />;
    return props.pane === 'mailbox' ? <MailboxPane {...props} /> : <SendingPane {...props} />;
  }
  if (props.routes.state !== 'ready') {
    const message = {
      loading: 'Reading mail settings…',
      denied: 'You do not have access to mail settings in this project.',
      unavailable: props.onRetry ? 'Mail settings could not be read.' : 'Mail settings could not be read. Try again later.',
    }[props.routes.state];
    return <>
      <p className="v2-quiet" role="status">{message}</p>
      {props.onRetry && props.routes.state !== 'loading'
        ? <Button type="button" variant="outline" onClick={props.onRetry}>Retry</Button> : null}
    </>;
  }
  if (props.pane === 'team') return <TeamPane {...props} />;
  const { mailboxes, truncated } = props.routes;
  const addresses = new Map<string, number>();
  for (const { address } of mailboxes) {
    if (address) {
      const key = address.toLowerCase();
      addresses.set(key, (addresses.get(key) ?? 0) + 1);
    }
  }
  const sending = props.pane === 'sending';
  return (
    <>
      <header className="v2-record-title"><h2>{sending ? 'Sending' : 'Mailbox'}</h2></header>
      {sending ? <p className="v2-quiet">Every reply requires review. Automatic sending is off.</p> : null}
      {truncated ? <p className="v2-callout">Showing the first {mailboxes.length} routes. More are available.</p> : null}
      {!mailboxes.length ? <p className="v2-quiet">No mailbox routes to show.</p> : null}
      {mailboxes.map((box, index) => {
        const shared = box.address && (addresses.get(box.address.toLowerCase()) ?? 0) > 1;
        const label = shared ? `${box.address} · Route ${index + 1}` : box.address || `Mailbox ${index + 1}`;
        return (
          <section key={index} className="v2-block min-w-0" aria-label={label}>
            <h3 className="wrap-anywhere">{label}</h3>
            <dl className="v2-fields">
              {!sending ? <>
                <div><dt>Provider</dt><dd>{box.provider === 'nylas' ? 'Nylas' : box.provider || 'Unknown'}</dd></div>
                <div><dt>Read mail</dt><dd>{box.read ? 'Allowed' : 'Not allowed'}</dd></div>
              </> : null}
              <div><dt>Sending</dt><dd>{box.sending === 'open' ? 'Open' : 'Stopped'}</dd></div>
              <div><dt>You can send</dt><dd>{box.send ? 'Yes' : 'No'}</dd></div>
            </dl>
          </section>
        );
      })}
      {!sending && props.muted ? <Muted muted={props.muted} /> : null}
    </>
  );
}

function Muted({ muted }: { muted: MutedSenders }) {
  return (
    <section className="v2-block min-w-0" aria-label="Muted senders">
      <h3>Muted senders</h3>
      <p className="v2-quiet">Their mail is only in All mail. The mailbox itself is not changed.</p>
      {muted.message ? <p role="alert" className="text-destructive">{muted.message}</p> : null}
      {muted.rows.length === 0 ? <p className="v2-quiet">Nobody. Mute a sender from their conversation.</p> : (
        <ul className="grid gap-1">
          {muted.rows.map((row) => (
            <li key={row.id} className="flex items-center justify-between gap-3 py-1">
              <span className="min-w-0 wrap-anywhere"><bdi dir="ltr">{row.address}</bdi> <span className="v2-quiet v2-small">· since {row.since}</span></span>
              <Button variant="outline" size="sm" className="shrink-0 [@media(max-width:760px)]:min-h-11" disabled={Boolean(muted.pending)} aria-label={`Unmute ${row.address}`} onClick={() => muted.onUnmute(row.id)}>
                {muted.pending === row.id ? 'Unmuting…' : 'Unmute'}
              </Button>
            </li>
          ))}
        </ul>
      )}
      {muted.truncated ? <p className="v2-quiet">Only the newest are shown.</p> : null}
    </section>
  );
}

function MailboxPane({ mailbox, onReconnect }: SingleMailbox) {
  return (
    <>
      <header className="v2-record-title">
        <h2>Mailbox</h2>
        <p className="v2-status">
          <span aria-hidden className="v2-dot" data-tone={mailbox.state === 'connected' ? 'done' : mailbox.state === 'attention' ? 'wait' : undefined} />
          {mailboxWord[mailbox.state]}
        </p>
      </header>
      {mailbox.reason ? <p className="v2-callout">{mailbox.reason}</p> : null}
      {(mailbox.state === 'attention' || mailbox.state === 'absent') && onReconnect ? (
        <div><Button onClick={onReconnect}>{mailbox.state === 'absent' ? 'Connect mailbox' : 'Reconnect'}</Button></div>
      ) : null}
      <dl className="v2-fields">
        <div><dt>Address</dt><dd>{mailbox.address ?? 'None'}</dd></div>
        <div><dt>Provider</dt><dd>{mailbox.provider}</dd></div>
        <div><dt>Read mail</dt><dd>{grantWord[mailbox.read]}</dd></div>
        <div><dt>Send mail</dt><dd>{grantWord[mailbox.send]}</dd></div>
        {mailbox.checked ? <div><dt>Last check</dt><dd>{mailbox.checked}</dd></div> : null}
      </dl>
      <p className="v2-quiet v2-small">Keys and tokens are stored on the server and are never shown here.</p>
    </>
  );
}

function TeamPane({ team, viewer }: TeamContent) {
  if (!team) {
    const name = viewer?.name?.trim();
    const email = viewer?.email?.trim();
    return (
      <>
        <header className="v2-record-title"><h2>Team</h2></header>
        <p className="v2-quiet">Only your account is shown here.</p>
        <section className="v2-block">
          <h3 className="wrap-anywhere">
            <strong>{name || email || 'You'}</strong>
            {name && email && email !== name ? <span className="v2-quiet v2-small"> · {email}</span> : null}
          </h3>
        </section>
      </>
    );
  }
  return (
    <>
      <header className="v2-record-title">
        <h2>Team</h2>
      </header>
      <ul className="v2-lines">
        {team.map((member) => (
          <li key={member.id}>
            <span className="v2-member">
              <Monogram initials={initialsOf(member.name)} size="small" />
              <span className="v2-line-main">
                <strong>{member.name}</strong>
                <span className="v2-quiet v2-small"> · {member.email}</span>
              </span>
              <span className="v2-quiet">{member.pending ? 'Invited' : member.role}</span>
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}

function SendingPane({ sending, onStopSending, onResumeSending }: SingleMailbox) {
  const open = sending.sending === 'open';
  return (
    <>
      <header className="v2-record-title">
        <h2>Sending</h2>
        <p className="v2-status">
          <span aria-hidden className="v2-dot" data-tone={open ? 'done' : 'stop'} />
          {open ? 'Open' : 'Stopped'}
        </p>
      </header>
      <dl className="v2-fields">
        <div><dt>Review</dt><dd>Before every send</dd></div>
        <div><dt>Automatic sending</dt><dd>Off</dd></div>
      </dl>
      <p className="v2-quiet">Every reply is sent only after a person reviews the exact text and presses Send.</p>
      {open && onStopSending ? (
        <div><Button variant="destructive" onClick={onStopSending}>Stop sending</Button></div>
      ) : null}
      {!open && onResumeSending ? (
        <div><Button onClick={onResumeSending}>Resume sending</Button></div>
      ) : null}
    </>
  );
}
