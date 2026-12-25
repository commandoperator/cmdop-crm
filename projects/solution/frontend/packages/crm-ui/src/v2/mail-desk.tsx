import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode, type Ref } from 'react';
import {
  Badge, Button, InputGroup, InputGroupAddon, InputGroupInput, Item, PanelLayoutProvider, usePanel, type PanelSpec,
} from '@djangocfg/ui-core/components';
import { AlarmClock, Archive, Check, ChevronLeft, Command, Flag, Forward, MoreHorizontal, PanelRight, Paperclip, RefreshCw, Reply, Search, Bell, BellOff, Undo2, UserPlus } from 'lucide-react';
import { ContactChannels, type ContactChannelState } from './contact-channels';
import { ConversationLabel, ConversationStamp, type ConversationLink, usePageTurn } from './controls';
import { CommandMenu, type CommandItem } from './command';
import { WhenPicker, type WhenChoice } from './when';
import type { DeskCount } from '../desk';
import { Capsule, CapsuleButton, NoSelection, ToolbarSearch, ToolbarSpacer, ToolbarTitle, WindowToolbar } from '@djangocfg/ui-core/components';
import { Monogram, PhoneBack, V2Shell, initialsOf, mailCountText, useV2Labels, type MailList as WorkList, type MailQueue, type V2Section } from './shell';
import {
  ImagePreview, ReplyDock, Thread, type AttachmentStatus, type Delivery, type ReplyDockProps, type ThreadAttachment, type ThreadMessage,
} from '@reforms-crm/conversations';

export { mailCountText } from './shell';
export type { MailQueue, MailList as MailWorkList } from './shell';

// CRM V2 Desk. A mail-client shell in Apple's design language. The component
// never fetches: the host passes typed data and handlers; an action without a handler is not drawn.
// Controls are ui-core components under the macOS preset; styles/ holds layout only.

export type MailSection = V2Section;

export type MailRow = Readonly<{
  id: string;
  sender: string;
  subject: string;
  /** One line of plain text; the host trims it. */
  preview: string;
  /** Host text ("10:24", "Mon"); the component reads no clock. */
  time: string;
  stamp?: ConversationLink['stamp'];
  unread?: boolean;
  attachment?: boolean;
  /** Short host note in the accent, e.g. "Draft ready" or "3 days". */
  note?: string;
  /** Which of the mailbox's names they wrote to, e.g. a brand; absent for the account itself. */
  brand?: string;
  /** Messages in the conversation; shown from 2. */
  count?: number;
  /** Host group heading, e.g. "New senders", "Today", "Earlier"; a heading shows where it changes. */
  group?: string;
}>;

export type MailListState =
  | { state: 'ready'; rows: readonly MailRow[]; refreshFailed?: boolean; detailsUnavailable?: boolean }
  | { state: 'loading' | 'unavailable' | 'denied' };

// A Desk message is a conversation message (@reforms-crm/conversations): one model for every channel.
export type MailMessage = ThreadMessage;
export type MailDelivery = Delivery;
export type MailAttachment = ThreadAttachment;
export type MailAttachmentStatus = AttachmentStatus;

export type MailConversation = Readonly<{
  subject: string;
  status: Exclude<MailQueue, 'all'> | null;
  messages: readonly MailMessage[];
  truncated?: boolean;
  refreshFailed?: boolean | 'busy';
  refreshing?: boolean;
  difference?: 'list-newer' | 'conversation-newer' | 'count' | 'sender' | 'sender-changed' | 'contact-saved';
}>;

export type MailConversationState =
  | { state: 'ready'; conversation: MailConversation }
  | { state: 'elsewhere'; openInAllMail: () => void }
  | { state: 'empty' | 'loading' | 'busy' | 'unavailable' | 'missing' | 'partial' };

export type MailPerson = Readonly<{
  name: string;
  initials: string;
  /** `false`: the sender is not in People yet. */
  known: boolean;
  /** Company or role when known. */
  line?: string;
  channels?: ContactChannelState;
  /** Offered only when the host can read this saved contact's affiliations. */
  companies?:
    | { state: 'idle' | 'failed'; load: () => void }
    | { state: 'loading'; cancel?: () => void }
    | { state: 'ready'; items: readonly { id: string; name: string }[]; more: boolean;
        next?: { state: 'ready' | 'loading' | 'failed'; load: () => void };
        open: (id: string) => void; close: () => void };
  conversationsTruncated?: boolean;
  conversations: readonly ConversationLink[];
  /** Host status of "Add to People", e.g. "Adding to People…" or a refusal in plain words. */
  notice?: string;
  /**
   * The sender's open opportunity beside the message: its stage, close probability with the
   * reason, the last two-way contact and the next follow-up, all host text. Absent: no open one, or no Sales grant.
   */
  client?: MailClient;
}>;

export type MailClient = Readonly<{
  dealId: string;
  deal: string;
  stage: string;
  /** e.g. "60%"; `reason`: why, e.g. "second viewing booked". */
  probability?: string;
  reason?: string;
  /** e.g. "Mon 14 Dec, they wrote". */
  lastContact?: string;
  /** e.g. "Fri 18 Dec", or "none". */
  nextFollowUp?: string;
}>;

export type MailDeskProps = {
  /** Mail's queues always; an engine list's count only when the host reads it (absent: unknown). */
  counts: Readonly<Record<MailQueue, DeskCount>> & Readonly<Partial<Record<WorkList, DeskCount>>>;
  queue: MailQueue | WorkList;
  list: MailListState;
  selectedId?: string | null;
  conversation: MailConversationState;
  person?: MailPerson | null;
  /** Phone: which screen of the stack shows. At desktop widths every column shows. */
  phoneView?: 'queues' | 'list' | 'conversation';
  /** Filter only already displayed sender, subject and preview text. A host search takes precedence. */
  filterLoaded?: boolean;
  search?: string;
  onSearch?: (text: string) => void;
  /** What a host search over all stored mail found. */
  found?: Readonly<{ count: number; atLeast?: boolean }>;
  /** There is older mail than the list shows. */
  older?: Readonly<{ load: () => void; loading?: boolean }>;
  onSelect?: (id: string) => void;
  onRetryList?: () => void;
  /** The newest message in the loaded queue. Mailbox sync time is unknown. */
  savedMail?: Readonly<{
    latest?: { iso: string; label: string };
    checking?: boolean;
    reload?: () => void;
  }>;
  /** Re-read stored rows and queues without requesting the conversation from the mailbox. */
  savedListCheck?: Readonly<{ check: () => void; checking: boolean; failed: boolean }>;
  onRetryConversation?: () => void;
  /** Phone: one step up the stack (conversation → list → queues). */
  onBack?: () => void;
  onReply?: () => void;
  /** The reply dock under the thread. With it, Reply focuses the dock and no separate Reply button is drawn. */
  reply?: ReplyDockProps;
  onForward?: () => void;
  onArchive?: () => void;
  /** Nothing more to do here: the conversation leaves its queue until a newer message. Only in the CRM. */
  onDone?: () => void;
  /** The open conversation is done; put it back in its queue. */
  onBringBack?: () => void;
  /** Mail from this sender needs no answer here, or does again. */
  onMute?: () => void;
  onUnmute?: () => void;
  donePending?: boolean;
  /** Automatic mail kept out of Needs reply: how many, and the way to look at it. */
  automatic?: Readonly<{ count: number; atLeast?: boolean; onOpen: () => void }>;
  /** What the last Done or its Undo came to, over the list. */
  doneNote?: Readonly<{ /** The sender was muted, not one conversation finished. */ muted?: boolean; /** The day it was put off to, in words. */ snoozed?: string; subject: string; state: 'done' | 'failed' | 'returning' | 'not-returned' | 'ask'; /** With `ask`: what muting would silence. */ ask?: string; onKeep?: () => void; onUndo?: () => void }>;
  /**
   * Snooze the open conversation until a day: it leaves the lists and comes back first on that
   * day. The host passes today (its clock), the day its holidays end and its quick choices. Absent without the grant.
   */
  snooze?: Readonly<{ today: string; holidaysEnd?: string; choices?: readonly WhenChoice[]; onSnooze: (until: string) => void }>;
  onFlag?: () => void;
  onMore?: () => void;
  onAddPerson?: () => void;
  /** Opens a known sender in People. */
  onOpenPerson?: () => void;
  /** Take the sender out of People again; "Add" then brings the same person back. */
  onRemovePerson?: () => void;
  /** Opens the sender's opportunity. */
  onOpenDeal?: (id: string) => void;
  onOpenConversation?: (id: string) => void;
  /** Open one attachment; without it attachments are listed but not openable. */
  onOpenAttachment?: (messageId: string, attachmentId: string) => void;
  /** Per attachment id: opening, or why it did not open (conversation-files U5). */
  attachmentStatus?: Readonly<Record<string, MailAttachmentStatus>>;
  /** An image opened in place over the thread; the host passes the link it got and closes it. */
  imagePreview?: Readonly<{ src: string; name: string }> | null;
  onCloseImagePreview?: () => void;
  onRetryImagePreview?: () => void;
  /** A call row in the thread: open the call, or join it while live. */
  onOpenCall?: (messageId: string) => void;
  onJoinCall?: (messageId: string) => void;
  /** The command menu (⌘K): places and commands the host can run. No menu without them. */
  commands?: readonly CommandItem[];
  onCommand?: (id: string) => void;
  /** Stories: open the menu on first render, with this search text. */
  commandsOpen?: boolean;
  commandQuery?: string;
};

// The person inspector is a ui-core panel: the person can hide it, the choice lasts the visit,
// and it gives way when the row is too narrow for sidebar, list and a readable conversation (about 960 px).
// Then the sender line in the conversation stands in for it. The phone stack never shows it.
const panels: readonly PanelSpec[] = [
  { id: 'person', defaultOpen: true, size: 280, priority: 1, collapsedMode: 'hidden', phoneMode: 'hidden' },
];

export function MailDesk(props: MailDeskProps) {
  return (
    <PanelLayoutProvider panels={panels} contentMinWidth={960} phoneQuery="(max-width: 760px)" cookieName="crm_v2_panels" className="contents v2-columns">
      <MailDeskBody key={props.filterLoaded ? props.queue : undefined} {...props} />
    </PanelLayoutProvider>
  );
}

function matchesMail(row: MailRow, terms: string[]) {
  const text = [row.sender, row.subject, row.preview].join(' ').normalize().toLowerCase();
  return terms.every(term => text.includes(term));
}

function MailDeskBody(props: MailDeskProps) {
  const labels = useV2Labels();
  const panel = usePanel('person');
  const { counts, queue, list, selectedId = null, conversation, person = null, phoneView = 'list' } = props;
  const count = counts[queue] ?? { state: 'unknown' };
  // Keep the full queue for selection, counts and access checks. Only the rendered rows change.
  const [filter, setFilter] = useState('');
  const phoneField = useRef<HTMLInputElement>(null);
  const desktopField = useRef<HTMLInputElement>(null);
  function clearFilter() {
    setFilter('');
    const field = phoneField.current?.getClientRects().length ? phoneField.current : desktopField.current;
    field?.focus();
  }
  const local = props.filterLoaded && !props.onSearch && list.state === 'ready' && list.rows.length > 0;
  const terms = local && filter.trim() ? filter.trim().normalize().toLowerCase().split(/\s+/) : [];
  const results = terms.length && list.state === 'ready'
    ? { ...list, rows: list.rows.filter(row => matchesMail(row, terms)) } : null;
  const search = local ? filter : props.search;
  const onSearch = local ? setFilter : props.onSearch;
  const placeholder = local ? 'Filter this list' : queue === 'all' ? 'Search all mail' : 'Search';
  const canCommand = Boolean(props.commands?.length && props.onCommand);
  const [menu, setMenu] = useState(Boolean(props.commandsOpen) && canCommand);
  useEffect(() => {
    if (!canCommand) return;
    const open = (event: globalThis.KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setMenu(true); }
    };
    window.addEventListener('keydown', open);
    return () => window.removeEventListener('keydown', open);
  }, [canCommand]);
  return (
    <V2Shell
      layout="mail"
      phoneView={phoneView === 'conversation' ? 'detail' : phoneView}
    >
      <section className="v2-list v2-pane bg-background" aria-label={labels.queues[queue]}>
        <header className="mac-toolbar v2-list-head">
          <PhoneBack onBack={props.onBack} label={labels.menu} />
          <ToolbarTitle title={labels.queues[queue]} subtitle={listSubtitle(count)} />
          <ToolbarSpacer />
          {canCommand ? (
            <Capsule><CapsuleButton icon={<Command aria-hidden />} label="Commands" title="Commands (⌘K)" onClick={() => setMenu(true)} /></Capsule>
          ) : null}
          {onSearch ? (
            <InputGroup className="v2-phone-search hidden [@media(max-width:760px)]:flex">
              <InputGroupAddon><Search aria-hidden /></InputGroupAddon>
              <InputGroupInput
                ref={phoneField}
                type="search"
                placeholder={placeholder}
                aria-label={placeholder}
                autoComplete="off"
                value={search ?? ''}
                onChange={event => onSearch(event.target.value)}
              />
            </InputGroup>
          ) : null}
        </header>
        {props.savedMail && list.state === 'ready' && isMailQueue(queue) && <SavedMailInfo {...props.savedMail} />}
        {((list.state === 'ready' && (list.refreshFailed || list.detailsUnavailable)) || (list.state === 'unavailable' && props.onRetryList)) ? (
          <div className="px-4 py-2 text-sm text-muted-foreground">
            {list.state === 'ready' && list.detailsUnavailable ? <p role="status">Conversation details are unavailable.</p> : null}
            {list.state === 'ready' && list.refreshFailed ? <p role="status">Could not refresh. Showing the last loaded list.</p> : null}
            {props.onRetryList ? <Button variant="link" size="sm" onClick={props.onRetryList}>Refresh list</Button> : null}
          </div>
        ) : null}
        {props.automatic && props.automatic.count > 0 && queue === 'reply' ? (
          <div className="flex items-center justify-between gap-2 px-4 text-sm text-muted-foreground">
            <span>{props.automatic.count}{props.automatic.atLeast ? '+' : ''} automatic {props.automatic.count === 1 && !props.automatic.atLeast ? 'message' : 'messages'} not listed</span>
            <Button variant="link" size="sm" className="min-h-11 px-0" onClick={props.automatic.onOpen}>Show in All mail</Button>
          </div>
        ) : null}
        {props.doneNote ? <DoneNote {...props.doneNote} /> : null}
        {results && list.state === 'ready' ? (
          <div className="flex items-center justify-between gap-2 px-4 text-sm text-muted-foreground">
            <span role="status">{results.rows.length
              ? `${results.rows.length} of ${list.rows.length} loaded`
              : 'No matches in the loaded list.'}</span>
            <Button variant="link" className="min-h-11 px-0" onClick={clearFilter}>Clear filter</Button>
          </div>
        ) : null}
        {props.found && list.state === 'ready' ? (
          <div className="flex items-center justify-between gap-2 px-4 text-sm text-muted-foreground">
            <span role="status">{props.found.count ? `${props.found.count}${props.found.atLeast ? '+' : ''} found in all mail` : 'Nothing found in all mail.'}</span>
            <Button variant="link" className="min-h-11 px-0" onClick={() => { props.onSearch?.(''); clearFilter(); }}>Clear search</Button>
          </div>
        ) : null}
        {props.found?.count !== 0 && results?.rows.length !== 0 && (
          <MailList key={queue} phoneView={phoneView} list={results ?? list} count={count} name={labels.queues[queue]} engine={!isMailQueue(queue)} selectedId={selectedId} onSelect={props.onSelect}
            older={terms.length ? undefined : props.older} />
        )}
      </section>

      <MailReader {...props} search={search} onSearch={onSearch} searchLabel={placeholder} searchRef={desktopField} conversation={conversation} person={person} />

      <aside {...panel.panelProps} hidden={!person || panel.mode !== 'open' || undefined}
        className="v2-inspector bg-background" aria-label="Person">
        {person ? <PersonCard person={person} selectedId={selectedId} onAddPerson={props.onAddPerson} onOpenPerson={props.onOpenPerson} onRemovePerson={props.onRemovePerson} onOpenConversation={props.onOpenConversation} onOpenDeal={props.onOpenDeal} /> : null}
      </aside>
      {canCommand ? (
        <CommandMenu open={menu} onOpenChange={setMenu} items={props.commands!} query={props.commandQuery}
          onRun={(id) => { setMenu(false); props.onCommand?.(id); }} />
      ) : null}
    </V2Shell>
  );
}

function DoneNote({ subject, state, onUndo, muted, snoozed, ask, onKeep }: NonNullable<MailDeskProps['doneNote']>) {
  if (state === 'ask') return (
    <div className="v2-undo flex-wrap" role="alertdialog" aria-label={`Mute ${subject}?`}>
      <span className="basis-full">Mute {subject}? {ask}</span>
      <Button variant="outline" size="sm" onClick={onUndo}>Mute anyway</Button>
      <Button autoFocus variant="outline" size="sm" onClick={onKeep}>Keep</Button>
    </div>
  );
  const words = {
    done: [muted ? 'Muted' : snoozed ? `Snoozed until ${snoozed}` : 'Done', 'Undo'], returning: [snoozed ? 'Snoozed' : 'Done', 'Bringing back…'], failed: ['Not saved', 'Try again'], 'not-returned': ['Not brought back', 'Try again'],
  }[state];
  return (
    <div className="v2-undo" role="status">
      <span className="line-clamp-2">{words[0]}: {subject}</span>
      {onUndo ? <Button variant="outline" size="sm" disabled={state === 'returning'} onClick={onUndo}>{words[1]}</Button> : null}
    </div>
  );
}

const isMailQueue = (queue: MailQueue | WorkList): queue is MailQueue => queue === 'reply' || queue === 'waiting' || queue === 'all';

function SavedMailInfo({ latest, checking, reload }: NonNullable<MailDeskProps['savedMail']>) {
  return (
    <details className="shrink-0 border-b border-border px-4 text-sm text-muted-foreground">
      <summary className="min-h-11 cursor-pointer py-3 focus-visible:outline-ring">
        {latest ? <>Newest saved message · <time className="inline-block" dateTime={latest.iso}>{latest.label}</time></> : 'Saved mail'}
      </summary>
      <p className="pb-2">This list shows mail saved in CRM. New messages may be missing.{latest ? ' The date covers loaded messages before filtering.' : ''}{reload ? ' Reloading checks CRM only.' : ''}</p>
      {reload && (
        <Button variant="link" size="sm" className="min-h-11 px-0" onClick={reload}
          aria-label="Reload saved mail" disabled={checking}>
          {checking ? 'Reloading…' : 'Reload saved mail'}
        </Button>
      )}
    </details>
  );
}

// An empty page is not proof of an empty queue. Only the host knows how much was checked.
function listSubtitle(count: DeskCount): string | undefined {
  const known = mailCountText(count);
  if (!known) return undefined;
  return known === '1' ? '1 conversation' : `${known} conversations`;
}

function MailList({ list, count, name, engine, selectedId, onSelect, phoneView, older }: {
  older?: MailDeskProps['older']; list: MailListState; count: DeskCount; name: string; engine: boolean; selectedId: string | null;
  onSelect?: (id: string) => void; phoneView: MailDeskProps['phoneView'];
}) {
  const ref = useRef<HTMLUListElement>(null);
  const opened = useRef<string | null>(null);
  const [returned, setReturned] = useState<string | null>(null);
  useEffect(() => {
    const id = opened.current;
    opened.current = phoneView === 'conversation' ? selectedId : null;
    if (!id || phoneView !== 'list' || !window.matchMedia('(max-width: 760px)').matches) return;
    // V2Window reveals the list after the page reports its new phone step.
    // Resolve the row by ID in the current results, never by its old position.
    const frame = requestAnimationFrame(() => {
      const row = ref.current?.querySelector<HTMLButtonElement>(`[data-row="${CSS.escape(id)}"]`);
      // Chromium can still report the hidden reader's Back button as active.
      // A visible control (for example the filter) already has the user's focus.
      const active = document.activeElement;
      if (!row?.getClientRects().length || (active !== document.body && active?.getClientRects().length)) return;
      row.focus({ preventScroll: true });
      row.scrollIntoView({ block: 'nearest' });
      setReturned(id);
    });
    return () => cancelAnimationFrame(frame);
  }, [phoneView, selectedId]);
  if (list.state !== 'ready') {
    // An engine list that cannot be read names itself, so a failing source never reads as "nothing to do".
    const text = engine
      ? { loading: `Loading ${name}…`, unavailable: `${name} cannot be read right now. Nothing is lost; try again later.`, denied: `You do not have access to ${name}.` }[list.state]
      : { loading: 'Loading mail…', unavailable: 'Mail is unavailable right now.', denied: 'You do not have access to this mailbox.' }[list.state];
    return <p className="px-6 py-4 text-sm text-muted-foreground" role="status">{text}</p>;
  }
  if (list.rows.length === 0) {
    const text = engine ? 'Nothing here.'
      : list.refreshFailed ? 'No conversations in the last loaded list.'
      : count.state === 'known' && count.value === 0 ? 'No saved conversations in this list.'
      : 'This list is incomplete. There may be more conversations.';
    return <p className="px-6 py-4 text-sm text-muted-foreground" role="status">{text}</p>;
  }
  const rows = list.rows;
  const focusRow = (id: string) => ref.current?.querySelector<HTMLElement>(`[data-row="${CSS.escape(id)}"]`)?.focus();
  // As in Mail: arrow keys (and j/k) move and open; Enter or Space opens the focused row (a button).
  function onKeyDown(event: KeyboardEvent<HTMLUListElement>) {
    if (event.metaKey || event.ctrlKey || event.altKey || !onSelect) return;
    const current = (event.target as HTMLElement).dataset.row ?? selectedId;
    const step = event.key === 'ArrowDown' || event.key === 'j' ? 1 : event.key === 'ArrowUp' || event.key === 'k' ? -1 : 0;
    if (!step) return;
    const at = rows.findIndex((row) => row.id === current);
    const next = rows[Math.min(Math.max(at + step, 0), rows.length - 1)];
    if (!next) return;
    event.preventDefault();
    onSelect(next.id);
    focusRow(next.id);
  }
  const cursor = selectedId ?? returned;
  const focusable = rows.some((row) => row.id === cursor) ? cursor : rows[0]!.id;
  return (
    <ul className="v2-rows v2-pane-scroll" aria-label="Conversations" ref={ref} onKeyDown={onKeyDown}>
      {rows.map((row, index) => {
        const starts = Boolean(row.group && row.group !== rows[index - 1]?.group);
        const selected = row.id === selectedId;
        return (
          <li key={row.id} className={starts ? 'v2-group-start' : undefined}>
            {starts ? <p className="px-3 pb-1 pt-3 text-xs font-semibold text-muted-foreground" aria-hidden>{row.group}</p> : null}
            <Item asChild size="sm" className="v2-row relative grid w-full cursor-default gap-0 py-2 pl-5 pr-3 text-left [@media(max-width:760px)]:aria-[current=true]:bg-transparent [@media(max-width:760px)]:aria-[current=true]:text-foreground">
              <button
                type="button"
                aria-current={selected ? 'true' : undefined}
                tabIndex={row.id === focusable ? 0 : -1}
                data-row={row.id}
                onClick={() => onSelect?.(row.id)}
              >
              {row.unread ? <span className="absolute left-1.5 top-[0.9rem] size-2 rounded-full bg-primary"><span className="sr-only">Unread</span></span> : null}
              <span className="flex items-baseline justify-between gap-2">
                <strong className="truncate text-base font-semibold">{row.sender}</strong>
                <span className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
                  {row.count && row.count > 1 ? <Badge variant="outline" className="v2-tag px-1.5 py-0 text-[11px]">{row.count}<span className="sr-only"> messages</span></Badge> : null}
                  {row.attachment ? <><Paperclip aria-hidden className="size-3" /><span className="sr-only">Attachment</span></> : null}
                  {!row.stamp && <time>{row.time}</time>}
                </span>
              </span>
              <span className="truncate text-base">{row.subject}</span>
              {row.stamp && <ConversationStamp stamp={row.stamp} />}
              <span className="line-clamp-2 text-sm text-muted-foreground">{row.preview}</span>
              {row.brand || row.note ? (
                <span className="mt-1 flex flex-wrap items-center gap-1.5">
                  {row.brand ? <Badge variant="outline" className="v2-tag w-fit"><span className="sr-only">Written to </span>{row.brand}</Badge> : null}
                  {row.note ? <Badge variant="secondary" className="v2-tag w-fit">{row.note}</Badge> : null}
                </span>
              ) : null}
              </button>
            </Item>
          </li>
        );
      })}
      {older ? (
        <li className="flex justify-center py-2">
          <Button variant="outline" size="sm" className="min-h-11" disabled={older.loading} onClick={older.load}>{older.loading ? 'Loading older mail…' : 'Show older mail'}</Button>
        </li>
      ) : null}
    </ul>
  );
}

const differences = {
  'list-newer': 'The list shows a newer message than this conversation.',
  'conversation-newer': 'This conversation has a newer message than the list shows.',
  count: 'The message count differs from the list.',
  sender: 'The latest sender differs from the saved list.',
  'sender-changed': 'The saved sender changed. Check the list before adding a contact.',
  'contact-saved': 'Contact saved. Check the list to open it.',
};

function MailReader(props: MailDeskProps & { person: MailPerson | null; searchLabel: string; searchRef: Ref<HTMLInputElement> }) {
  const labels = useV2Labels();
  const panel = usePanel('person');
  const inline = panel.mode !== 'open';
  const { conversation, person, savedListCheck } = props;
  // Mail's toolbar groups: answer (Reply · Forward), file (Archive), mark (Flag · More). A tool without a handler is not drawn.
  const tool = (label: string, icon: ReactNode, handler?: () => void, className?: string) =>
    handler ? <CapsuleButton key={label} icon={icon} label={label} onClick={handler} className={className} /> : null;
  const ready = conversation.state === 'ready';
  const [snoozing, setSnoozing] = useState(false);
  // The form belongs to the conversation it was opened on.
  useEffect(() => setSnoozing(false), [props.selectedId]);
  const snooze = props.snooze;
  // As Done: about the saved row, so it works while the mailbox does not answer.
  const snoozeTool = tool('Snooze', <AlarmClock aria-hidden />, snooze && props.selectedId ? () => setSnoozing(true) : undefined);
  return (
    <article className="v2-reader v2-pane bg-background" aria-label="Conversation" data-person-inline={inline || undefined}>
      <WindowToolbar label="Conversation actions" className="v2-toolbar">
        <PhoneBack onBack={props.onBack} label={labels.queues[props.queue]} />
        {/* Done is about the saved row, so it works while the mailbox does not answer. */}
        {(props.onDone || props.onBringBack) && props.selectedId ? (
          <Button variant="outline" size="sm" className="[@media(max-width:760px)]:min-h-10" disabled={props.donePending} onClick={props.onDone ?? props.onBringBack}>
            {props.onDone ? <Check aria-hidden /> : <Undo2 aria-hidden />}{props.onDone ? 'Done' : 'Bring back'}
          </Button>
        ) : null}
        {(props.onMute || props.onUnmute) && props.selectedId ? (
          <Button variant="outline" size="sm" className="[@media(max-width:760px)]:min-h-10" disabled={props.donePending} onClick={props.onMute ?? props.onUnmute}>
            {props.onMute ? <BellOff aria-hidden /> : <Bell aria-hidden />}{props.onMute ? 'Mute sender' : 'Unmute sender'}
          </Button>
        ) : null}
        {/* Actions act on the open conversation: none are drawn before one is open. */}
        {ready ? (
          <>
            {props.onRetryConversation ? (
              <Capsule>
                <CapsuleButton icon={<RefreshCw aria-hidden />} label="Refresh conversation"
                  disabled={conversation.conversation.refreshing} onClick={props.onRetryConversation} />
              </Capsule>
            ) : null}
            <span className="contents [@media(max-width:760px)]:hidden">
              <Capsule>{tool('Reply', <Reply aria-hidden />, props.onReply)}{tool('Forward', <Forward aria-hidden />, props.onForward)}</Capsule>
            </span>
            <Capsule>{tool('Archive', <Archive aria-hidden />, props.onArchive)}{snoozeTool}</Capsule>
            <Capsule>{tool('Flag', <Flag aria-hidden />, props.onFlag)}{tool('More', <MoreHorizontal aria-hidden />, props.onMore)}</Capsule>
          </>
        ) : snoozeTool ? <Capsule>{snoozeTool}</Capsule> : null}
        <ToolbarSpacer />
        {person && !panel.yielded ? (
          <span className="contents [@media(max-width:760px)]:hidden">
            <Capsule><CapsuleButton icon={<PanelRight aria-hidden />} label="Person" {...panel.toggleProps} /></Capsule>
          </span>
        ) : null}
        {props.onSearch ? <ToolbarSearch ref={props.searchRef} placeholder={props.searchLabel} autoComplete="off" value={props.search} onValueChange={props.onSearch} className="v2-desk-search" /> : null}
        {props.onReply && !props.reply && conversation.state === 'ready' ? (
          <Button className="v2-phone-reply hidden [@media(max-width:760px)]:inline-flex" onClick={props.onReply}><Reply aria-hidden />Reply</Button>
        ) : null}
      </WindowToolbar>
      {inline && ready && person?.client ? (
        // Without the panel (a narrow window, the phone) the opportunity is one line above the thread, a link to it.
        <p className="v2-client-strip">
          <span>{person.client.deal} · {person.client.stage}{person.client.probability ? ` · ${person.client.probability}` : ''}</span>
          {props.onOpenDeal ? <Button variant="link" size="sm" className="h-auto px-0" onClick={() => props.onOpenDeal!(person.client!.dealId)}>Open</Button> : null}
        </p>
      ) : null}
      {snooze && snoozing ? (
        <div className="v2-snooze">
          <WhenPicker title="Snooze until" level={2} today={snooze.today} holidaysEnd={snooze.holidaysEnd} choices={snooze.choices} action="Snooze"
            onPick={(day) => { setSnoozing(false); snooze.onSnooze(day); }} onCancel={() => setSnoozing(false)} />
        </div>
      ) : null}
      {conversation.state === 'ready' ? (
        // The thread is its own scroller (conversations package): with the dock it opens at the newest message.
        <Thread
          key={props.selectedId ?? conversation.conversation.messages[0]?.id ?? 'empty'}
          className="v2-pane-scroll"
          contentClassName="v2-thread"
          messages={conversation.conversation.messages}
          start={props.reply ? 'end' : 'start'}
          avatar={(message) => <Monogram initials={initialsOf(message.from)} size="small" />}
          onOpenAttachment={props.onOpenAttachment}
          attachmentStatus={props.attachmentStatus}
          onOpenCall={props.onOpenCall}
          onJoinCall={props.onJoinCall}
          header={(
            <>
              <h2 className="text-xl font-semibold tracking-tight">{conversation.conversation.subject}</h2>
              {conversation.conversation.difference ? (
                <div className="text-sm text-muted-foreground">
                  <span role="status">{differences[conversation.conversation.difference]}</span>
                  {savedListCheck ? (
                    <Button variant="link" size="sm" aria-label="Check saved list" disabled={savedListCheck.checking} onClick={savedListCheck.check}>
                      {savedListCheck.checking ? 'Checking saved list…' : 'Check saved list'}
                    </Button>
                  ) : null}
                  {savedListCheck?.failed && !savedListCheck.checking ? <p role="status">Could not check the saved list.</p> : null}
                </div>
              ) : null}
              {conversation.conversation.refreshFailed ? (
                <div className="text-sm text-muted-foreground">
                  <span role="status">{conversation.conversation.refreshFailed === 'busy'
                    ? 'The mailbox is busy. Showing the last loaded conversation.'
                    : 'Could not refresh. Showing the last loaded conversation.'}</span>
                  {props.onRetryConversation ? (
                    <Button variant="link" size="sm" disabled={conversation.conversation.refreshing} onClick={props.onRetryConversation}>Retry conversation</Button>
                  ) : null}
                </div>
              ) : null}
              {conversation.conversation.truncated ? (
                <p className="text-sm text-muted-foreground">Some messages in this conversation are not shown.</p>
              ) : null}
              {conversation.conversation.status ? (
                <p className="mt-1 flex items-center gap-2 text-sm text-muted-foreground">
                  <span aria-hidden className="size-1.5 rounded-full bg-muted-foreground" />
                  {labels.queues[conversation.conversation.status]}
                </p>
              ) : null}
              {inline && person ? (
                <div className="v2-phone-person text-sm text-muted-foreground">
                  <strong className="text-foreground">{person.name}</strong>
                  {person.known ? (person.line ? ` · ${person.line}` : null) : ` · Not in ${labels.sections.people} yet`}
                  {!person.known && props.onAddPerson ? (
                    <Button variant="link" className="h-auto basis-full justify-start px-0" onClick={props.onAddPerson}>Add to {labels.sections.people}</Button>
                  ) : null}
                  {person.known && props.onOpenPerson ? (
                    <Button variant="link" className="h-auto basis-full justify-start px-0" onClick={props.onOpenPerson}>Open in {labels.sections.people}</Button>
                  ) : null}
                  {person.known && props.onRemovePerson ? (
                    <Button variant="link" className="h-auto basis-full justify-start px-0 text-muted-foreground" onClick={props.onRemovePerson}>Remove from {labels.sections.people}</Button>
                  ) : null}
                  {person.notice ? <span role="status">{person.notice}</span> : null}
                  {person.known && person.channels ? <ContactChannels compact channels={person.channels} /> : null}
                  {person.known && person.companies ? <SenderCompanies companies={person.companies} inline /> : null}
                  <SenderConversations inline person={person} selectedId={props.selectedId} onOpen={props.onOpenConversation} />
                </div>
              ) : null}
            </>
          )}
          footer={props.onReply && !props.reply ? (
            <div className="v2-reply-bar">
              <Button onClick={props.onReply}><Reply aria-hidden />Reply</Button>
            </div>
          ) : null}
        />
      ) : (
        <div className="v2-pane-scroll">
          <NoSelection>
            <span className="block">{{
              empty: 'No Conversation Selected',
              loading: 'Loading conversation…',
              missing: 'Conversation not found.',
              partial: 'Only part of the list loaded. Try again to find this conversation.',
              elsewhere: 'This conversation is saved in All mail.',
              busy: 'The mailbox is busy. Try again in a moment.',
              unavailable: 'This conversation cannot be read right now.',
            }[conversation.state]}</span>
            {conversation.state === 'elsewhere' && (
              <Button variant="outline" size="sm" className="min-h-11" onClick={conversation.openInAllMail}>Open in All mail</Button>
            )}
            {props.onRetryConversation && (conversation.state === 'busy' || conversation.state === 'unavailable' || conversation.state === 'partial') ? (
              <Button variant="outline" size="sm" className="min-h-11" onClick={props.onRetryConversation}>Retry conversation</Button>
            ) : null}
          </NoSelection>
        </div>
      )}
      {/* Pinned under the scrolling thread, inside the reader: nothing covers the list, the sidebar or the thread. */}
      {ready && props.reply ? <ReplyDock {...props.reply} /> : null}
      {props.onCloseImagePreview ? <ImagePreview preview={props.imagePreview ?? null} onClose={props.onCloseImagePreview}
        onRetry={props.onRetryImagePreview} /> : null}
    </article>
  );
}

/** The sender's open opportunity in the person panel; the facts the reply depends on, and a way to it. */
function ClientCard({ client, onOpenDeal }: { client: MailClient; onOpenDeal?: (id: string) => void }) {
  const labels = useV2Labels();
  const facts: [string, string | undefined][] = [
    ['Stage', client.stage], ['Close probability', client.probability && (client.reason ? `${client.probability} · ${client.reason}` : client.probability)],
    ['Last two-way contact', client.lastContact], ['Next follow-up', client.nextFollowUp],
  ];
  return (
    <section className="mt-6 w-full text-left" aria-label={labels.terms.deal}>
      <h3 className="mb-1 text-sm font-semibold">{labels.terms.deal}</h3>
      <p className="m-0 font-medium">{client.deal}</p>
      <dl className="v2-fields v2-client-facts">
        {facts.filter(([, value]) => value).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
      {onOpenDeal ? <Button variant="link" className="h-auto px-0" onClick={() => onOpenDeal(client.dealId)}>Open the {labels.terms.deal.toLowerCase()}</Button> : null}
    </section>
  );
}

function SenderConversations({ person, selectedId, onOpen, inline }: {
  person: MailPerson; selectedId?: string | null; onOpen?: (id: string) => void; inline?: boolean;
}) {
  const others = person.conversations.filter(item => item.id !== selectedId);
  const note = person.conversationsTruncated
    ? <p className="basis-full text-sm text-muted-foreground">Only part of the mailbox was checked.</p> : null;
  if (!others.length || (inline && !onOpen)) return note;
  const content = (
    <>
      {note}
      <ul className="divide-y divide-border">
        {others.map(item => (
          <li key={item.id}>
            <Button variant="ghost" className="h-auto min-h-11 w-full justify-start px-0 py-2 text-left font-normal whitespace-normal [overflow-wrap:anywhere]"
              onClick={() => onOpen?.(item.id)} disabled={!onOpen}>
              <ConversationLabel {...item} />
            </Button>
          </li>
        ))}
      </ul>
    </>
  );
  if (inline) return (
    <details key={JSON.stringify(others.map(item => item.id))} className="min-w-0 basis-full text-foreground">
      <summary className="min-h-11 cursor-pointer py-3 font-medium">Other conversations</summary>
      {content}
    </details>
  );
  return (
    <div className="mt-6 w-full min-w-0 text-left">
      <h3 className="mb-1 text-sm font-semibold">Conversations</h3>
      {content}
    </div>
  );
}

function SenderCompanies({ companies, inline }: { companies: NonNullable<MailPerson['companies']>; inline?: boolean }) {
  const labels = useV2Labels();
  const expanded = companies.state === 'ready';
  const next = expanded ? companies.next : undefined;
  const turn = usePageTurn(expanded ? companies.items : [], expanded && companies.more, next?.state);
  const pending = companies.state === 'loading';
  return (
    <div className={inline ? 'min-w-0 basis-full' : 'w-full min-w-0'}>
      <Button variant="link" className={inline ? 'min-h-11 px-0' : 'h-auto'}
        aria-expanded={expanded} aria-disabled={pending && !companies.cancel}
        onClick={expanded ? companies.close : pending ? companies.cancel : companies.load}>
        {expanded ? 'Hide companies' : pending ? (companies.cancel ? 'Cancel company lookup' : 'Loading companies…')
          : companies.state === 'failed' ? 'Retry companies' : 'Show companies'}
      </Button>
      {pending && companies.cancel && <p role="status" className="text-sm">Loading companies…</p>}
      {companies.state === 'failed' ? <p role="status" className="text-sm">Companies could not be loaded.</p> : null}
      {expanded ? (
        <div className="grid min-w-0 gap-1 text-sm">
          {!companies.items.length && !companies.more ? <p role="status">No linked companies.</p> : null}
          <div className="grid max-h-60 min-w-0 gap-1 overflow-y-auto p-1">
            {companies.items.map(({ id, name }) => (
              <Button key={id} ref={id === turn.targetId ? turn.target : undefined}
                variant="outline" className="h-auto min-h-11 min-w-0 whitespace-normal [overflow-wrap:anywhere]"
                onClick={() => companies.open(id)}>{name}</Button>
            ))}
          </div>
          {next ? <>
            {next.state === 'failed' && <p role="status">More companies could not be loaded.</p>}
            <Button variant="outline" className="min-h-11" aria-disabled={next.state === 'loading'}
              onClick={next.state === 'loading' ? undefined : () => turn.load(next.load)}>
              {next.state === 'loading' ? 'Loading more…' : next.state === 'failed' ? 'Retry more companies' : 'More companies'}
            </Button>
          </> : companies.more ? <p>Open in {labels.sections.people} to see more companies.</p> : null}
        </div>
      ) : null}
    </div>
  );
}

function PersonCard({ person, selectedId, onAddPerson, onOpenPerson, onRemovePerson, onOpenConversation, onOpenDeal }: {
  person: MailPerson; selectedId: string | null; onAddPerson?: () => void; onOpenPerson?: () => void; onRemovePerson?: () => void; onOpenConversation?: (id: string) => void; onOpenDeal?: (id: string) => void;
}) {
  const labels = useV2Labels();
  return (
    <div className="grid justify-items-center gap-1 px-4 py-5 text-center">
      <Monogram initials={person.initials} />
      <p className="mt-2 text-lg font-semibold">{person.name}</p>
      <p className="text-sm text-muted-foreground">{person.known ? person.line ?? `In ${labels.sections.people}` : `Not in ${labels.sections.people} yet`}</p>
      {!person.known && onAddPerson ? (
        <Button variant="link" className="h-auto" onClick={onAddPerson}><UserPlus aria-hidden />Add to {labels.sections.people}</Button>
      ) : null}
      {person.known && onOpenPerson ? (
        <Button variant="link" className="h-auto" onClick={onOpenPerson}>Open in {labels.sections.people}</Button>
      ) : null}
      {person.known && onRemovePerson ? (
        <Button variant="link" className="h-auto text-muted-foreground" onClick={onRemovePerson}>Remove from {labels.sections.people}</Button>
      ) : null}
      {person.notice ? <p className="text-sm text-muted-foreground" role="status">{person.notice}</p> : null}
      {person.known && person.channels ? <ContactChannels compact channels={person.channels} /> : null}
      {person.known && person.companies ? <SenderCompanies companies={person.companies} /> : null}
      {person.client ? <ClientCard client={person.client} onOpenDeal={onOpenDeal} /> : null}
      <SenderConversations person={person} selectedId={selectedId} onOpen={onOpenConversation} />
    </div>
  );
}
