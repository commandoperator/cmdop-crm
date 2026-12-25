'use client';

// Production Desk on the CRM V2 `MailDesk`. This file only
// wires data; it draws nothing of its own.
// - Queues and counts: the obligations read. A polled conversation needs a reply when its newest message is not
//   from the mailbox, and waits on them otherwise. "All mail" is the stored summaries.
// - Rows: the stored summary of each conversation (subject, snippet, time, count, unread, People match), never a
//   body. Senders not in People are grouped first under "New senders".
// - Reader: the live conversation, read only when a row is opened, as plain text with safe links (`MailBody`).
// - Person: "Add to People" for an unknown sender when the grant allows it, "Open in People" otherwise.
// - Reply: only where the deployment switches sending on and the person may send (`useReply`).
import { useReply } from './reply';
import { useNavigate } from '@djangocfg/ui-core/hooks';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  MailBody, MailDesk as MailDeskView, MorningBrief, dayText, initialsOf, parseWhen, type BriefPosition, type MorningBriefProps,
  type MailConversation, type MailAttachment, type MailAttachmentStatus, type DeskCount, type MailConversationState, type MailListState, type MailPerson, type MailQueue, type MailRow,
} from '@reforms-crm/ui';
import {
  crmWorkspaceInboxThread, crmWorkspaceInboxThreadFileLink, crmDirectoryPresence, crmWorkspaceInboxSenderMute, crmWorkspaceInboxThreadDone, crmWorkspaceInboxThreadSender, crmWorkspaceInboxThreadSnooze,
} from '../_lib/api/generated/endpoints/crm/crm';
import { openByLink } from '../_lib/attachment-open';
import { crmDirectoryAccess, crmWorkspaceObligations } from '../_lib/gateway/browser-reads';
import {
  DESK_GC_MS, DESK_LIST_REFRESH_MS, DESK_LIST_STALE_MS, deskMailThreadKey, deskMailThreadsKey, deskObligationsKey,
  deskPeopleAccessKey, deskThreadStaleTime,
} from '../_lib/gateway/desk-query-cache.mjs';
import { crmPaths, isCrmUuid, mailQueue } from '../_lib/routes';
import { keptBecause, refusalReason } from './kept-because';
import { retireContactLists } from '../_lib/gateway/directory-query-cache.mjs';
import { stampConversations } from './mail-stamps';
import { addressKey, latestSavedMessage, readMailSummaries, relatedThreads, when, WrongMailbox } from './mail-summaries';
import { useContactChannels } from './contact-channels';
import { useMailArchive } from './mail-archive';
import { useSenderCompanies } from './contact-mail';
import { mailCommands } from './mail-commands';
import { snoozeDays } from './snooze-days';
import { ProjectAccess } from './project-access';
import { todayHostView } from './today-view';
import { useWorkspaceHost } from './workspace-host';
import { morningBrief } from './morning-brief';
import { useWorkspaceSearch, useReportNavCounts, useOpenMenu, useWorkspacePlace } from './workspace-nav';

type Scope = { tenantId: string; projectId: string; principalId: string; sessionVersion: number };
type Threads = Awaited<ReturnType<typeof readMailSummaries>>;
type Thread = Awaited<ReturnType<typeof crmWorkspaceInboxThread>>;
type Summary = Threads['threads'][number];
type AddState = 'idle' | 'changed' | 'adding' | 'failed' | 'no-address' | { savedOnList: number };

const read = { validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
const mailSource = (id: string | null) => id?.startsWith('mail:') ? id.slice(5) : null;
const unknown: DeskCount = { state: 'unknown' };

// A successful list GET reads stored summaries. Only compare what the two reads actually show.
// Neither timestamp tells us when the mailbox was last polled.
// Undefined means there isn't enough evidence to confirm the sender or show a conflict.
function compareMessages(summary: Summary | null, thread: Thread): MailConversation['difference'] | 'matched' {
  if (!summary || thread.state !== 'ready' || !thread.messages.length) return;
  const listed = Date.parse(summary.latestMessageAt);
  const displayed = Math.max(...thread.messages.map(message => Date.parse(message.receivedAt)));
  if (displayed > listed) return 'conversation-newer';
  if (!thread.truncated) {
    if (listed > displayed) return 'list-newer';
    if (summary.messageCount !== thread.messages.length) return 'count';
  }
  if (listed === displayed && summary.senderEmail) {
    const sender = addressKey(summary.senderEmail);
    // Several messages can share a timestamp. A missing author cannot establish a match.
    const latest = thread.messages.filter(message => Date.parse(message.receivedAt) === displayed);
    if (latest.some(message => message.author && addressKey(message.author) !== sender)) return 'sender';
    if (latest.every(message => message.author)) return 'matched';
  }
}

// conversation-files U1: a listed file as the Thread draws it. The listing knows only the type the sender claimed, so
// an image is "image/*" (opens in place; the files origin sniffs the bytes) and anything Django will not show downloads.
type LiveFile = Thread['messages'][number]['files'][number];
function attachment(file: LiveFile, id: string): MailAttachment {
  const size = file.size >= 1024 * 1024 ? `${(file.size / (1024 * 1024)).toFixed(1)} MB` : `${Math.max(1, Math.round(file.size / 1024))} KB`;
  if (file.tooLarge) return { id, name: file.name, size };
  return file.kind === 'Image' ? { id, name: file.name, size, type: 'image/*', inline: true }
    : file.kind === 'PDF file' ? { id, name: file.name, size, type: 'application/pdf' } : { id, name: file.name, size };
}

class MailboxBusy extends Error {}

function status(error: unknown) {
  return error instanceof Error && error.name === 'APIError' && 'statusCode' in error ? error.statusCode : null;
}

// Django verifies this exact tuple under the same tenant lock as the poller.
async function senderTag(snapshot: string) {
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(snapshot));
  return '"' + Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('') + '"';
}

// Muting silences everything an address sends, so these ask once.
const muteDoubts: Record<string, string> = {
  person: 'You have a card for this person. All their mail would go quiet.',
  lead: 'This person has an open lead. All their mail would go quiet.',
  shared: 'Many people may write through this address. Everything from it would go quiet, new clients too.',
};
type DoneState = { muted?: boolean; snoozed?: string; /** The same day as the server takes it, for Try again. */ day?: string; ask?: string; sourceId: string; subject: string; state: 'saving' | 'failed' | 'done' | 'returning' | 'not-returned' | 'ask' };
type RemoveState = 'removing' | 'failed' | 'in-deal' | 'marked';
const removeNotes: Record<RemoveState, string> = {
  removing: 'Removing from People…',
  failed: 'The person could not be removed. Try again.',
  'in-deal': 'This person is in an open deal, so they stay in People.',
  marked: 'This person asked not to be contacted, so the card stays as a reminder.',
};
const addNotes: Record<Extract<AddState, 'adding' | 'failed' | 'no-address'>, string> = {
  adding: 'Adding to People…',
  failed: 'The person could not be added. Try again.',
  'no-address': 'This conversation has no sender address to add.',
};

function subjectOf(summary: Summary | null | undefined) {
  return summary ? summary.subject.trim() || '(no subject)' : 'Subject unavailable';
}

function row(id: string, fallbackName: string, summary: Summary | undefined): MailRow {
  return {
    id,
    sender: summary?.senderName || summary?.senderEmail || fallbackName || 'Unknown sender',
    subject: subjectOf(summary),
    preview: summary?.snippet ?? '',
    time: summary ? when(summary.latestMessageAt) : '',
    unread: summary?.unread,
    count: summary?.messageCount,
    brand: summary?.brand ?? undefined,
    group: !summary ? undefined : summary.contactId ? 'In People' : 'New senders',
  };
}

/** New senders first, the rest in the server's order; a heading only when both groups are present. */
function grouped(rows: MailRow[]): MailRow[] {
  if (rows.some(item => !item.group)) return rows.map(item => ({ ...item, group: undefined }));
  const fresh = rows.filter(item => item.group === 'New senders');
  const known = rows.filter(item => item.group !== 'New senders');
  if (fresh.length === 0 || known.length === 0) return rows.map(item => ({ ...item, group: undefined }));
  return [...fresh, ...known];
}

// A refused auxiliary read replaces any previously successful result. Transient errors keep the last valid read.
async function optionalRead<T>(request: Promise<T>): Promise<T | null> {
  try { return await request; }
  catch (error) {
    if (status(error) === 403) return null;
    throw error;
  }
}

export function MailDesk({ sales = false, checkedListAt, resume, onDenied, onRefresh, ...scope }: Scope & {
  sales?: boolean; checkedListAt?: number; resume?: { id: string }; onRefresh: () => void; onDenied: (level: 'project' | 'thread') => void;
}) {
  const host = useWorkspaceHost();
  const { tenantId, projectId, principalId } = scope;
  const { navigate } = useNavigate();
  const queryClient = useQueryClient();
  // A thread address never authorizes a read. Match it to this viewer's queue first.
  const params = useWorkspaceSearch();
  const asked = params?.get('queue');
  const place = useWorkspacePlace();
  const briefPosition = useRef<BriefPosition | null>(null);
  const returnTo = useRef<MorningBriefProps['returnTo']>(undefined);
  const requestedQueue = mailQueue(asked);
  const ids = params?.getAll('thread') ?? [];
  const validQueue = !params?.has('queue') || (asked === requestedQueue && params.getAll('queue').length === 1);
  const requested = validQueue && ids.length === 1 && isCrmUuid(ids[0]) ? ids[0] : null;
  const phoneView = ids.length ? 'conversation' : 'list';
  const [adds, setAdds] = useState<Record<string, AddState>>({});
  const [finished, setFinished] = useState<DoneState | null>(null);
  const [removal, setRemoval] = useState<{ contactId: string; state: RemoveState } | null>(null);
  const commands = useRef(new Map<string, string>());

  // ProjectInbox owns the return check. A window event must not race the project grant.
  const listRefresh = {
    refetchOnWindowFocus: false, refetchOnReconnect: false,
    refetchInterval: DESK_LIST_REFRESH_MS, refetchIntervalInBackground: false,
  } as const;
  const obligations = useQuery({
    queryKey: deskObligationsKey(scope),
    queryFn: ({ signal }) => optionalRead(crmWorkspaceObligations(tenantId, projectId, { signal, ...read })),
    staleTime: DESK_LIST_STALE_MS, gcTime: DESK_GC_MS, retry: false,
    ...listRefresh,
  });
  // Subject, address and People match of each conversation: the stored summary, never a body.
  const threads = useQuery({
    queryKey: deskMailThreadsKey(scope),
    queryFn: ({ signal }) => readMailSummaries(scope, signal),
    staleTime: DESK_LIST_STALE_MS, gcTime: DESK_GC_MS, retry: false,
    ...listRefresh,
  });
  // Contact actions require their own current grant. The server checks both grants again.
  const access = useQuery({
    queryKey: deskPeopleAccessKey(scope),
    queryFn: ({ signal }) => optionalRead(crmDirectoryAccess(tenantId, projectId, { signal })),
    staleTime: DESK_LIST_STALE_MS, gcTime: DESK_GC_MS, retry: false,
    refetchOnWindowFocus: false, refetchOnReconnect: false,
  });

  const archive = useMailArchive(scope, requestedQueue === 'all' && asked !== 'brief');
  const directoryReadable = access.isSuccess && access.data?.read === true;
  // The newest page is read most often, so its row wins over the same one in an older read.
  const summaries = new Map<string, Summary>([...(archive.data?.threads ?? []), ...(threads.data?.threads ?? [])].map(t => [t.sourceId, t]));
  // Tasks also feed Waiting on Today. The Desk only lists mail, so use the same source for rows and totals.
  const mail = obligations.data?.sources.find(source => source.id === 'mail');
  const view = obligations.data && mail && mail.coverage !== 'unavailable' ? todayHostView({
    today: obligations.data.today,
    sources: [mail],
    items: obligations.data.items.filter(item => item.sourceId === 'mail' && mailSource(item.id)),
  }, host.profile, 'today') : null;
  const kinds = new Map((view?.all.items ?? []).map(item => [item.id, item]));

  // A reply can move a conversation between queues while its link is saved or open.
  // Follow only this viewer's mail item. Keep All mail unfiltered and keep the
  // same thread observer across the move, even when its cached body is stale.
  const currentKind = requested && obligations.isSuccess && kinds.get(`mail:${requested}`)?.kind;
  const queue = requestedQueue !== 'all' && (currentKind === 'reply' || currentKind === 'waiting')
    ? currentKind : requestedQueue;

  const all = threads.data;
  const today = obligations.data?.today;
  const counts: Record<MailQueue, DeskCount> = {
    reply: obligations.isError ? unknown : view?.counts.reply ?? unknown,
    waiting: obligations.isError ? unknown : view?.counts.waiting ?? unknown,
    all: threads.isError || !all || (all.truncated && all.threads.length === 0) ? unknown
      : { state: all.truncated ? 'at_least' : 'known', value: all.threads.length },
  };
  const reportCounts = useReportNavCounts();
  const openMenu = useOpenMenu();

  // Back on the phone hides the reader. Compare only rows we can still list with bodies already
  // opened in this session, without subscribing to them or extending their cache lifetime.
  function savedRow(id: string, name: string, summary?: Summary): MailRow {
    const saved = row(id, name, summary);
    if (!summary) return saved;
    const cached = queryClient.getQueryState<Thread>(deskMailThreadKey(scope, summary.sourceId));
    // A refresh error leaves the last opened messages in cache. They can still show a
    // discrepancy, but only a successful read can confirm a sender for grouping.
    const comparison = cached?.data ? compareMessages(summary, cached.data) : undefined;
    const note = comparison === 'conversation-newer' ? 'Newer message in conversation'
      : comparison === 'sender' ? 'Sender differs' : comparison === 'count' ? 'Message count differs'
      : summary.queue === 'automatic' ? 'Automatic' : summary.queue === 'done' ? 'Done' : summary.queue === 'archived' ? 'Not in the inbox' : summary.queue === 'muted' ? 'Muted'
      : summary.wakeOn && today ? (summary.queue === 'snoozed' ? `Snoozed until ${dayText(summary.wakeOn, today)}` : `Back since ${dayText(summary.wakeOn, today)}`) : undefined;
    const group = directoryReadable && kinds.get(id)?.kind !== 'waiting' && summary.senderEmail && threads.isSuccess
      && (!cached?.data || (cached.status === 'success' && comparison === 'matched')) ? saved.group : undefined;
    return { ...saved, group, note };
  }

  let list: MailListState;
  const more = queue === 'all' && archive.active ? archive : null;
  if (more?.searching || (more && more.data)) {
    list = more.data
      ? { state: 'ready', refreshFailed: more.read.isRefetchError,
          rows: grouped(more.data.threads.map(t => savedRow(`mail:${t.sourceId}`, t.senderEmail ?? '', summaries.get(t.sourceId)))) }
      : { state: more.read.isError ? (status(more.read.error) === 403 ? 'denied' : 'unavailable') : 'loading' };
  } else if (queue === 'all') {
    list = threads.data
      ? { state: 'ready', refreshFailed: threads.isRefetchError || Boolean(more?.read.isError),
          rows: grouped(threads.data.threads.map(t => savedRow(`mail:${t.sourceId}`, t.senderEmail ?? '', t))) }
      : { state: threads.isPending ? 'loading' : status(threads.error) === 403 ? 'denied' : 'unavailable' };
  } else {
    list = view
      ? { state: 'ready', refreshFailed: obligations.isRefetchError || threads.isRefetchError,
          detailsUnavailable: threads.isLoadingError,
          rows: grouped(view.all.items.filter(item => item.kind === queue)
            .map(item => savedRow(item.id, item.name, summaries.get(mailSource(item.id) ?? '')))) }
      : { state: obligations.isPending ? 'loading' : obligations.data === null ? 'denied' : 'unavailable' };
  }

  if (list.state === 'ready') {
    const rows = stampConversations(list.rows, summaries,
      item => mailSource(item.id) ?? '', item => [item.sender, item.subject]);
    list = { ...list, rows };
  }

  // Only date messages in this queue. A successful GET does not date a mailbox sync.
  const latest = list.state === 'ready' && !list.refreshFailed && threads.isSuccess
    ? latestSavedMessage(list.rows.map(({ id }) => summaries.get(mailSource(id) ?? ''))) : undefined;
  const listed = (id: string) => list.state === 'ready' && list.rows.some(row => row.id === id);
  // While a search narrows All mail, the open conversation stays open.
  const selectedId = requested && (listed(`mail:${requested}`) || (queue === 'all' && archive.searching && summaries.has(requested))) ? `mail:${requested}` : null;
  const sourceId = mailSource(selectedId);
  // Links from the earlier, single-list Inbox may point to mail outside Needs reply.
  const unlisted = requested && !selectedId && list.state === 'ready';
  const inAllMail = unlisted && queue !== 'all' && threads.isSuccess && summaries.has(requested);
  const legacy = !asked && inAllMail && !threads.isFetching && obligations.isSuccess && !obligations.isFetching;
  // An explicit queue stays selected until the reader chooses the saved summary.
  // A legacy URL also relies on All mail, which can have its own page limit.
  const partialLookup = unlisted && (counts[queue].state !== 'known' || (!asked && all?.truncated));
  const checkingLookup = unlisted && (threads.isFetching || (queue !== 'all' && obligations.isFetching));
  // A legacy link can still match All mail. A failed lookup cannot establish absence.
  const retryLookup = requested && !sourceId && (list.state === 'unavailable' ||
    (list.state === 'ready' && (list.refreshFailed || threads.isLoadingError)));
  function retryPartialLookup() {
    if (queue === 'all') void threads.refetch({ cancelRefetch: false });
    else checkSavedList();
  }
  function retryList() {
    if (more?.read.isError && !more.read.isFetching) void more.read.refetch();
    if (threads.isError && !threads.isFetching) void threads.refetch();
    if (queue !== 'all' && (obligations.isError || !view) && !obligations.isFetching) void obligations.refetch();
  }
  function checkSavedList() {
    void threads.refetch({ cancelRefetch: false }).then(result => {
      if (!result.isSuccess || !snapshot || add !== 'changed') return;
      // A successful, deliberate recheck may find the same sender again. Never retry the POST here.
      setAdds(current => {
        if (current[snapshot] !== 'changed') return current;
        const next = { ...current };
        delete next[snapshot];
        return next;
      });
    });
    void obligations.refetch({ cancelRefetch: false });
  }
  useEffect(() => {
    if (!requested) return;
    if (queue !== requestedQueue || legacy) {
      navigate(crmPaths.mailThread(projectId, requested, legacy ? 'all' : queue), { replace: true, scroll: false });
    }
  }, [legacy, requested, requestedQueue, queue, navigate, projectId]);
  // Returning from People requires a router-owned history entry, even for a query-only change.
  function openConversation(id: string) {
    const source = mailSource(id);
    if (!isCrmUuid(source) || (!listed(id) && !summaries.has(source)) || selectedId === id) return;
    navigate(crmPaths.mailThread(projectId, source, listed(id) ? queue : 'all'), { scroll: false });
  }
  const summary = sourceId ? summaries.get(sourceId) ?? null : null;
  const item = selectedId ? kinds.get(selectedId) ?? null : null;

  const live = useQuery({
    queryKey: deskMailThreadKey(scope, sourceId ?? 'none'),
    enabled: sourceId !== null,
    refetchOnReconnect: false,
    queryFn: async ({ signal }): Promise<Thread> => {
      const data = await crmWorkspaceInboxThread(tenantId, projectId, sourceId!, { signal, ...read });
      if (data.sourceId !== sourceId) throw new WrongMailbox('Another conversation was returned');
      // A busy response is temporary. Preserve the last permitted read in this query only.
      // An unavailable response must still replace it, and denial clears the cache below.
      if (data.state === 'busy') throw new MailboxBusy();
      return data;
    },
    staleTime: q => deskThreadStaleTime(q.state.data), gcTime: DESK_GC_MS, retry: false, refetchOnWindowFocus: false,
  });

  // React Query retains previous data on a failed refresh. A denial must win over any cached result.
  const sessionDenied = [threads, obligations, access, live, archive.read].some(q => status(q.error) === 401);
  const listDenied = [threads, archive.read].some(q => status(q.error) === 403 || q.error instanceof WrongMailbox);
  const threadDenied = sourceId && (status(live.error) === 403 || live.error instanceof WrongMailbox);
  const denied = sessionDenied || listDenied ? 'project' : threadDenied ? 'thread' : null;

  // A summary outage must not stop the mailbox checks while the reader stays
  // on this tab. The initial read and the refresh on return have a fresh grant.
  const listSettledAt = Math.max(threads.dataUpdatedAt, threads.errorUpdatedAt);
  const lastList = useRef(listSettledAt);
  useEffect(() => {
    const previous = lastList.current;
    lastList.current = listSettledAt;
    if (!denied && previous && listSettledAt !== previous && listSettledAt !== checkedListAt) onRefresh();
  }, [listSettledAt, denied, checkedListAt, onRefresh]);

  // Only resume the person's pending selection, once, if it is still listed
  // after the fresh grant. A normal return never reloads an open conversation.
  const resumed = useRef<typeof resume>(undefined);
  const needsList = Boolean(resume && resume !== resumed.current && resume.id === sourceId
    && list.state === 'ready' && list.refreshFailed);
  const refetchBody = live.refetch;
  useEffect(() => {
    if (needsList || !resume || resumed.current === resume) return;
    resumed.current = resume;
    if (!denied && resume.id === sourceId) void refetchBody({ cancelRefetch: false });
  }, [denied, needsList, resume, sourceId, refetchBody]);

  useLayoutEffect(() => {
    if (denied) onDenied(denied);
  }, [denied, onDenied]);
  useEffect(() => {
    if (!denied) reportCounts({ 'queue.reply': counts.reply, 'queue.waiting': counts.waiting, 'queue.all': counts.all });
  });

  // Files open through a one-use link on the files origin; nothing passes through this origin.
  const [fileStatus, setFileStatus] = useState<Record<string, MailAttachmentStatus>>({});
  const [imagePreview, setImagePreview] = useState<{ src: string; name: string; messageId: string; attachmentId: string } | null>(null);
  const files = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    const controller = new AbortController();
    files.current = controller;
    setFileStatus({});
    setImagePreview(null);
    return () => controller.abort();
  }, [sourceId, live.data]);
  const snapshot = summary && JSON.stringify(['crm-sender-v1', summary.sourceId, summary.senderName || '', summary.senderEmail || '']);
  const add = snapshot ? adds[snapshot] ?? 'idle' : 'idle';
  const comparison = live.data && compareMessages(summary, live.data);
  const savedWithoutList = typeof add === 'object' && add.savedOnList === threads.dataUpdatedAt && threads.isRefetchError;
  const difference = comparison !== 'matched' ? comparison : add === 'changed' ? 'sender-changed'
    : savedWithoutList ? 'contact-saved' : undefined;
  // The contact endpoint acts on the saved sender. Never infer a contact from a stale queue item.
  // A queue refresh can see an outgoing reply before the saved summary changes.
  // Withdraw the previous sender's actions immediately, including in All mail.
  const senderReady = item?.kind !== 'waiting' && directoryReadable && threads.isSuccess
    && live.isSuccess && comparison === 'matched' && !difference;
  const contactId = senderReady ? summary?.contactId : null;
  function refuseDirectory(expired: boolean) {
    if (expired) return onDenied('project');
    // A directory refusal withdraws all sender actions, leaving the independent Inbox grant.
    const queryKey = deskPeopleAccessKey(scope);
    void queryClient.cancelQueries({ queryKey, exact: true });
    queryClient.setQueryData(queryKey, null);
  }
  const confirmed = denied ? null : contactId;
  const companies = useSenderCompanies(scope, sourceId, confirmed,
    id => navigate(crmPaths.company(projectId, id)), refuseDirectory);
  // A second conversation may belong to the same contact. Each visit needs its own explicit lookup.
  const selection = useMemo(() => isCrmUuid(confirmed) && snapshot ? { id: confirmed } : null,
    [tenantId, projectId, principalId, scope.sessionVersion, snapshot, confirmed]);
  const channels = useContactChannels(tenantId, projectId, selection, record => refuseDirectory(record === null));
  const inBrief = asked === 'brief' && place?.area === 'brief' && place.view === 'morning';
  const readingBrief = obligations.isPending || threads.isPending || obligations.isFetching || threads.isFetching;
  const readyBrief = inBrief && !denied && !readingBrief
    && obligations.isSuccess && obligations.data !== null && threads.isSuccess;
  useLayoutEffect(() => {
    // The row target belongs to one Back navigation. A later tab check must
    // not pull the reader away from the control they have since selected.
    if (readyBrief || denied || obligations.data === null) returnTo.current = undefined;
    if (denied || obligations.data === null) briefPosition.current = null;
  }, [readyBrief, denied, obligations.data]);
  // An answer goes to the sender of the newest message, whom the live read just confirmed.
  const newest = live.data?.state === 'ready' ? live.data.messages.at(-1) : undefined;
  const answer = useReply({
    tenantId, projectId, sourceId: sourceId ?? null, mayReply: live.data?.mayReply === true && !live.isRefetchError,
    name: newest?.authorName ?? '', email: newest?.author ?? '', onDenied, onSent: () => { void live.refetch({ cancelRefetch: false }); checkSavedList(); },
  });
  if (denied) return null;
  if (asked === 'brief') {
    if (!inBrief)
      return <ProjectAccess message="Morning brief is not available here." />;
    if (obligations.data === null)
      return <MorningBrief brief={{ state: 'denied' }} onBack={openMenu} />;
    // The brief combines two reads. A new queue must not link through a previous summary.
    if (readingBrief)
      return <MorningBrief brief={{ state: 'loading' }} onBack={openMenu} />;
    if (!obligations.isSuccess || !threads.isSuccess)
      return <ProjectAccess message="Morning brief unavailable." retry={checkSavedList} />;
    const { brief, links } = morningBrief(obligations.data, summaries, projectId, sales);
    return <MorningBrief brief={brief} position={briefPosition} onBack={openMenu} returnTo={returnTo.current}
      onReload={() => { returnTo.current = undefined; checkSavedList(); }}
      canOpen={(_, id) => links.has(id)}
      onOpen={(key, id) => {
        const target = links.get(id);
        if (target) {
          returnTo.current = { key, id };
          navigate(target, { scroll: false });
        }
      }} />;
  }
  const filesOf = (messageId: string) => live.data?.state === 'ready'
    ? (live.data.messages[Number(messageId)]?.files ?? []) : [];
  async function openFile(messageId: string, attachmentId: string) {
    const signal = files.current?.signal;
    if (!signal || signal.aborted) return;
    const source = sourceId;
    const listed = filesOf(messageId)[Number(attachmentId.split(':')[1])];
    if (!source || !listed || listed.tooLarge) {
      if (listed?.tooLarge) setFileStatus(c => ({ ...c, [attachmentId]: { state: 'problem', problem: 'too-large' } }));
      return;
    }
    const file = attachment(listed, attachmentId);
    // A PDF goes to a tab opened now, on the click: one opened after the request would be blocked.
    const tab = file.type === 'application/pdf' ? window.open('', '_blank') : null;
    if (tab) tab.opener = null;
    const closeTab = () => tab?.close();
    signal.addEventListener('abort', closeTab, { once: true });
    setFileStatus(c => ({ ...c, [attachmentId]: { state: 'busy' } }));
    const outcome = await openByLink(file, {
      signal,
      getLink: async () => {
        try {
          const link = await crmWorkspaceInboxThreadFileLink(tenantId, projectId, source, { ref: listed.ref }, { ...read, signal });
          return { status: 200, url: link.url };
        } catch (error) {
          const code = status(error);
          return { status: typeof code === "number" ? code : 503 };
        }
      },
      openTab: url => { if (!tab) return false; tab.location.href = url; return true; },
      save: url => {
        const a = document.createElement('a');
        a.href = url; a.rel = 'noopener noreferrer';
        a.click();
      },
    });
    signal.removeEventListener('abort', closeTab);
    if (signal.aborted) return;
    if (outcome.kind !== 'opened') closeTab();
    if (outcome.kind === 'problem' && outcome.problem === 'denied') return onDenied('thread');
    if (outcome.kind === 'preview') setImagePreview({ src: outcome.src, name: outcome.name, messageId, attachmentId });
    if (outcome.kind === 'signin') {
      onDenied('project');
      window.location.reload();
      return;
    }
    setFileStatus(c => {
      const next = { ...c };
      if (outcome.kind === 'problem') next[attachmentId] = { state: 'problem', problem: outcome.problem };
      else delete next[attachmentId];
      return next;
    });
  }

  const conversation: MailConversationState = !ids.length ? { state: 'empty' }
    : !sourceId && (list.state === 'loading' || legacy || checkingLookup || (requested && threads.isPending)) ? { state: 'loading' }
    : !sourceId && (list.state !== 'ready' || retryLookup) ? { state: 'unavailable' }
    : !sourceId && requested && inAllMail ? { state: 'elsewhere', openInAllMail: () => openConversation('mail:' + requested) }
    : !sourceId ? { state: partialLookup ? 'partial' : 'missing' }
    : needsList && !live.data ? { state: 'unavailable' }
    : live.data?.state === 'ready' ? {
        state: 'ready',
        conversation: {
          subject: subjectOf(summary),
          truncated: live.data.truncated,
          refreshFailed: live.error instanceof MailboxBusy ? 'busy' : live.isRefetchError,
          refreshing: live.isFetching,
          difference,
          status: summary && !difference && !live.isRefetchError && !threads.isError && !obligations.isError
            && (item?.kind === 'reply' || item?.kind === 'waiting') ? item.kind : null,
          messages: [...live.data.messages.map((message, index) => ({
            id: String(index),
            from: message.authorName || message.author || 'Unknown sender',
            mine: false,
            address: message.authorName && message.author ? message.author : undefined,
            time: when(message.receivedAt),
            body: <MailBody body={message.body} truncated={message.bodyTruncated} />,
            attachments: (message.files ?? []).map((file, n) => attachment(file, `${index}:${n}`)),
          })), ...(answer.letter && !live.data.messages.some(m => m.body.trim() === answer.letter!.body.trim()) ? [{
            id: 'answer', from: 'You', mine: true, time: '', body: <MailBody body={answer.letter.body} truncated={false} />, delivery: answer.letter.delivery, deliveryNote: answer.letter.note,
          }] : [])],
        },
      }
    : { state: live.isPending || live.isFetching ? 'loading' : live.error instanceof MailboxBusy ? 'busy' : 'unavailable' };

  const senderName = summary?.senderName || summary?.senderEmail || item?.name || '';
  const person: MailPerson | null = sourceId && summary && senderReady ? {
    name: senderName,
    initials: initialsOf(senderName) || '?',
    known: Boolean(contactId),
    channels,
    companies,
    line: contactId ? 'In People' : undefined,
    conversationsTruncated: threads.data?.truncated,
    conversations: relatedThreads([...summaries.values()].sort((a, b) => Date.parse(b.latestMessageAt) - Date.parse(a.latestMessageAt)), contactId, summary.senderEmail)
      .map(t => ({ id: `mail:${t.sourceId}`, subject: t.subject, senderEmail: t.senderEmail, stamp: t.stamp })),
    notice: contactId && removal?.contactId === contactId ? removeNotes[removal.state]
      : typeof add === 'object' || add === 'idle' || add === 'changed' ? undefined : addNotes[add],
  } : null;

  async function addPerson(source: string) {
    if (!snapshot || !canAdd) return;
    const commandId = commands.current.get(snapshot) ?? crypto.randomUUID();
    commands.current.set(snapshot, commandId);
    setAdds(current => ({ ...current, [snapshot]: 'adding' }));
    try {
      const options = { ...read, headers: { 'If-Match': await senderTag(snapshot) } };
      const result = await crmWorkspaceInboxThreadSender(tenantId, projectId, source, { commandId }, options);
      if (result.sourceId !== source) throw new Error('Another conversation was answered');
      // A replay may also be the first successful response this tab sees.
      retireContactLists(queryClient, scope);
      // The old list still offers Add until it resolves the contact. Keep this click pending across the refresh.
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: deskMailThreadsKey(scope) }),
        queryClient.invalidateQueries({ queryKey: deskObligationsKey(scope), exact: true }),
      ]);
      commands.current.delete(snapshot);
      // A failed GET cannot undo the POST. Offer only a list retry until fresh data replaces this snapshot.
      const listState = queryClient.getQueryState(deskMailThreadsKey(scope));
      setAdds(current => {
        if (listState?.status === 'error') return { ...current, [snapshot]: { savedOnList: listState.dataUpdatedAt } };
        const next = { ...current };
        delete next[snapshot];
        return next;
      });
    } catch (error) {
      const code = status(error);
      // The sender write also checks mailbox access. Discard cached mail before a fresh grant can reopen the list.
      if (code === 401) return onDenied('project');
      if (code === 403) return onDenied('thread');
      if (code === 412) commands.current.delete(snapshot);
      const state = code === 412 ? 'changed' : code === 409 ? 'no-address' : 'failed';
      setAdds(current => ({ ...current, [snapshot]: state }));
    }
  }

  /** Done is about the newest message the list showed. A newer one keeps the conversation in its queue, or brings it back later. */
  async function setDone(source: string, seen: string, subject: string, done: boolean) {
    if (finished?.state === 'saving' || finished?.state === 'returning') return;
    setFinished({ sourceId: source, subject, state: done ? 'saving' : 'returning' });
    try {
      const result = await crmWorkspaceInboxThreadDone(tenantId, projectId, source, { done, seen }, read);
      if (result.sourceId !== source) throw new Error('Another conversation was answered');
      // Leave the conversation before its row goes: an address without a row reads as "not found".
      if (done && result.done && sourceId === source && queue !== 'all') navigate(crmPaths.deskQueue(projectId, queue), { replace: true, scroll: false });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: deskMailThreadsKey(scope) }),
        queryClient.invalidateQueries({ queryKey: deskObligationsKey(scope), exact: true }),
      ]);
      setFinished(done && result.done ? { sourceId: source, subject, state: 'done' } : null);
    } catch (error) {
      const code = status(error);
      if (code === 401) return onDenied('project');
      if (code === 403) return onDenied('thread');
      setFinished({ sourceId: source, subject, state: done ? 'failed' : 'not-returned' });
    }
  }
  /** Put off until a day: out of its queue until then, or until a newer message. The way back is the same as from Done. */
  async function snooze(source: string, seen: string, subject: string, day: string) {
    if (!today || finished?.state === 'saving' || finished?.state === 'returning') return;
    const note = { sourceId: source, subject, day, snoozed: dayText(day, today) };
    setFinished({ ...note, state: 'saving' });
    try {
      const result = await crmWorkspaceInboxThreadSnooze(tenantId, projectId, source, { day, seen }, read);
      if (result.sourceId !== source) throw new Error('Another conversation was answered');
      if (result.wakeOn && sourceId === source && queue !== 'all') navigate(crmPaths.deskQueue(projectId, queue), { replace: true, scroll: false });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: deskMailThreadsKey(scope) }),
        queryClient.invalidateQueries({ queryKey: deskObligationsKey(scope), exact: true }),
      ]);
      setFinished(result.wakeOn ? { ...note, state: 'done' } : null);
    } catch (error) {
      const code = status(error);
      if (code === 401) return onDenied('project');
      if (code === 403) return onDenied('thread');
      setFinished({ ...note, state: 'failed' });
    }
  }
  /** The sender's mail leaves both queues, also what comes later, until they are unmuted here or in Settings. */
  async function setMuted(source: string, sender: string, muted: boolean, sure = false) {
    if (finished?.state === 'saving' || finished?.state === 'returning') return;
    const note = { muted: true, sourceId: source, subject: sender };
    setFinished({ ...note, state: muted ? 'saving' : 'returning' });
    try {
      const result = await crmWorkspaceInboxSenderMute(tenantId, projectId, source, { muted, sure }, read);
      if (result.sourceId !== source || result.muted !== muted) throw new Error('Another conversation was answered');
      if (muted && sourceId === source && queue !== 'all') navigate(crmPaths.deskQueue(projectId, queue), { replace: true, scroll: false });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: deskMailThreadsKey(scope) }),
        queryClient.invalidateQueries({ queryKey: deskObligationsKey(scope), exact: true }),
      ]);
      setFinished(muted ? { ...note, state: 'done' } : null);
    } catch (error) {
      const code = status(error);
      if (code === 401) return onDenied('project');
      if (code === 403) return onDenied('thread');
      const doubt = refusalReason(error);
      setFinished(doubt ? { ...note, state: 'ask', ask: muteDoubts[doubt] ?? muteDoubts.person } : { ...note, state: muted ? 'failed' : 'not-returned' });
    }
  }
  const doneSeen = finished ? summaries.get(finished.sourceId)?.latestMessageAt : undefined;

  /** Undo of Add: the sender is a stranger again and "Add to People" brings the same person back. */
  async function removePerson(id: string) {
    if (removal?.contactId === id && removal.state === 'removing') return;
    setRemoval({ contactId: id, state: 'removing' });
    try {
      const result = await crmDirectoryPresence(tenantId, projectId, 'contact', id, { commandId: crypto.randomUUID(), present: false }, read);
      if (result.id !== id || result.present) throw new Error('Another record was answered');
      retireContactLists(queryClient, scope);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: deskMailThreadsKey(scope) }),
        queryClient.invalidateQueries({ queryKey: deskObligationsKey(scope), exact: true }),
      ]);
      setRemoval(null);
    } catch (error) {
      const code = status(error);
      if (code === 401) return onDenied('project');
      if (code === 403) return onDenied('thread');
      setRemoval({ contactId: id, state: keptBecause(error) ?? 'failed' });
    }
  }
  const canRemove = Boolean(contactId && access.data?.create && !(removal?.contactId === contactId && removal.state !== 'failed'));

  const canAdd = Boolean(person && add !== 'adding' && !contactId && access.data?.create);

  const name = senderName || 'the sender';
  const menu = mailCommands({
    sales,
    sender: contactId ? { action: 'open', name }
      : canAdd ? { action: 'add', name, email: summary?.senderEmail ?? '' } : undefined,
  });
  function runCommand(id: string) {
    if (id === 'go-reply' || id === 'go-waiting' || id === 'go-all') {
      navigate(crmPaths.deskQueue(projectId, id.slice(3) as MailQueue));
    } else if (id === 'go-people') navigate(crmPaths.people(projectId));
    else if (id === 'go-sales') navigate(crmPaths.salesPipeline(projectId));
    else if (id === 'go-settings') navigate(crmPaths.settings(projectId));
    else if (id === 'add-person' && canAdd && sourceId) void addPerson(sourceId);
    else if (id === 'open-person' && contactId) navigate(crmPaths.person(projectId, contactId));
  }

  return (
    <MailDeskView
      key={JSON.stringify([tenantId, projectId, principalId, scope.sessionVersion])}
      filterLoaded
      counts={counts}
      queue={queue}
      list={list}
      selectedId={selectedId}
      conversation={conversation}
      person={person}
      phoneView={phoneView}
      onSelect={openConversation}
      onRetryList={retryList}
      search={queue === 'all' ? archive.text : undefined}
      onSearch={queue === 'all' ? archive.setText : undefined}
      found={more?.searching && more.data ? { count: more.data.threads.length, atLeast: more.data.truncated } : undefined}
      older={queue === 'all' && archive.older && (more?.data ?? (archive.searching ? undefined : threads.data))?.truncated
        ? { load: archive.older, loading: archive.loadingOlder || (archive.active && archive.read.isLoading) } : undefined}
      savedMail={list.state === 'ready' ? {
        latest, checking: threads.isFetching || obligations.isFetching,
        reload: list.refreshFailed || list.detailsUnavailable || (requested && !selectedId) ? undefined : checkSavedList,
      } : undefined}
      savedListCheck={difference && difference !== 'list-newer' ? {
        check: checkSavedList, checking: threads.isFetching || obligations.isFetching,
        failed: threads.isError || obligations.isError,
      } : undefined}
      onRetryConversation={needsList ? retryList : sourceId ? () => { void live.refetch({ cancelRefetch: false }); }
        : retryLookup ? retryList : partialLookup ? retryPartialLookup : undefined}
      onBack={() => { if (ids.length) navigate(crmPaths.deskQueue(projectId, queue), { scroll: false }); else openMenu(); }}
      onAddPerson={canAdd && sourceId ? () => void addPerson(sourceId) : undefined}
      automatic={threads.data ? {
        count: threads.data.threads.filter(t => t.queue === 'automatic').length, atLeast: threads.data.truncated,
        onOpen: () => navigate(crmPaths.deskQueue(projectId, 'all'), { scroll: false }),
      } : undefined}
      reply={answer.dock}
      onDone={summary && (summary.queue === 'reply' || summary.queue === 'waiting')
        ? () => void setDone(summary.sourceId, summary.latestMessageAt, subjectOf(summary), true) : undefined}
      onBringBack={summary?.queue === 'done' || summary?.queue === 'snoozed' ? () => void setDone(summary.sourceId, summary.latestMessageAt, subjectOf(summary), false) : undefined}
      snooze={today && summary && (summary.queue === 'reply' || summary.queue === 'waiting') ? {
        ...snoozeDays(today, new Date(), parseWhen),
        onSnooze: day => void snooze(summary.sourceId, summary.latestMessageAt, subjectOf(summary), day),
      } : undefined}
      onMute={summary?.senderEmail && summary.queue !== 'muted' ? () => void setMuted(summary.sourceId, summary.senderName || summary.senderEmail!, true) : undefined}
      onUnmute={summary?.queue === 'muted' ? () => void setMuted(summary.sourceId, summary.senderName || summary.senderEmail || 'the sender', false) : undefined}
      donePending={finished?.state === 'saving' || finished?.state === 'returning'}
      doneNote={finished && finished.state !== 'saving' ? {
        muted: finished.muted, snoozed: finished.snoozed, subject: finished.subject, state: finished.state,
        ask: finished.ask, onKeep: () => setFinished(null),
        onUndo: finished.state === 'ask' ? () => void setMuted(finished.sourceId, finished.subject, true, true) : finished.muted ? () => void setMuted(finished.sourceId, finished.subject, finished.state === 'failed') : doneSeen && finished.day && finished.state === 'failed' ? () => void snooze(finished.sourceId, doneSeen, finished.subject, finished.day!)
          : doneSeen ? () => void setDone(finished.sourceId, doneSeen, finished.subject, finished.state === 'failed') : undefined,
      } : undefined}
      onRemovePerson={canRemove && contactId ? () => void removePerson(contactId) : undefined}
      onOpenPerson={contactId ? () => navigate(crmPaths.person(projectId, contactId)) : undefined}
      onOpenConversation={openConversation}
      onOpenAttachment={(messageId, attachmentId) => void openFile(messageId, attachmentId)}
      attachmentStatus={fileStatus}
      imagePreview={imagePreview}
      onCloseImagePreview={() => setImagePreview(null)}
      onRetryImagePreview={imagePreview ? () => {
        setImagePreview(null);
        void openFile(imagePreview.messageId, imagePreview.attachmentId);
      } : undefined}
      commands={menu}
      onCommand={runCommand}
    />
  );
}
