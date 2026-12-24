import { stampConversations } from './mail-stamps.ts';
import { crmWorkspaceInboxThreads, crmWorkspaceInboxThreadsSearch } from '../_lib/api/generated/endpoints/crm/crm';

export class WrongMailbox extends Error {}

export async function readMailSummaries({ tenantId, projectId, principalId }: {
  tenantId: string; projectId: string; principalId: string;
}, signal: AbortSignal, page?: { after?: string; search?: string }) {
  const options = { signal, validation: 'strict', expectedStatus: 200, cache: 'no-store' } as const;
  // Search words go in a body: an address stands in server logs.
  const data = page?.search ? await crmWorkspaceInboxThreadsSearch(tenantId, projectId, { search: page.search, after: page.after ?? null }, options)
    : await crmWorkspaceInboxThreads(tenantId, projectId, page?.after ? { after: page.after } : undefined, options);
  if (data.tenantId !== tenantId || data.projectId !== projectId || data.viewerId !== principalId)
    throw new WrongMailbox('Mail for another scope was returned');
  return data;
}

/** The newest pages one after another. A conversation that moved up meanwhile stands once, where it is now. */
export async function readMailPages(scope: Parameters<typeof readMailSummaries>[0], signal: AbortSignal, pages: number, search: string) {
  const found = new Map<string, Threads[number]>();
  let page = await readMailSummaries(scope, signal, search ? { search } : undefined);
  for (let n = 1; ; n += 1) {
    for (const row of page.threads) if (!found.has(row.sourceId)) found.set(row.sourceId, row);
    const last = page.threads.at(-1);
    if (n >= pages || !page.truncated || !last) break;
    page = await readMailSummaries(scope, signal, { after: last.sourceId, ...(search ? { search } : {}) });
  }
  return { ...page, threads: [...found.values()].sort((a, b) => Date.parse(b.latestMessageAt) - Date.parse(a.latestMessageAt)) };
}

type Threads = Awaited<ReturnType<typeof readMailSummaries>>['threads'];

// Both the contact card and the sender panel use Django's project-scoped link.
// An unlinked sender can only match other unlinked mail at that address.
export function relatedThreads(threads: Threads, contactId: string | null | undefined, email?: string | null) {
  const key = email && addressKey(email);
  const matches = threads.filter(row => contactId
    ? row.contactId === contactId
    : !row.contactId && key && row.senderEmail && addressKey(row.senderEmail) === key);
  // Decide before omitting the open thread in Inbox, and only across this person's mail.
  const addresses = new Set(matches.flatMap(row => row.senderEmail ? [addressKey(row.senderEmail)] : []));
  const rows = matches.map(row => ({
    sourceId: row.sourceId, subject: row.subject.trim() || '(no subject)', latestMessageAt: row.latestMessageAt,
    senderEmail: addresses.size > 1 ? row.senderEmail ?? undefined : undefined,
  }));
  return stampConversations(rows, new Map(matches.map(row => [row.sourceId, row])),
    row => row.sourceId, row => [row.subject, row.senderEmail ? addressKey(row.senderEmail) : '']);
}

// The directory retains local-part case and folds only the domain.
export function addressKey(email: string) {
  const at = email.lastIndexOf('@');
  return at < 0 ? email : email.slice(0, at) + email.slice(at).toLowerCase();
}

// Host clock: the component reads none. Today shows the time, other days the date.
const timeOf = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' });
const dayOf = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short' });
export function when(iso: string) {
  const at = new Date(iso);
  return at.toDateString() === new Date().toDateString() ? timeOf.format(at) : dayOf.format(at);
}

const messageDate = new Intl.DateTimeFormat(undefined, {
  year: 'numeric', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short',
});

export function latestSavedMessage(summaries: readonly ({ latestMessageAt: string } | undefined)[]) {
  let latest = -Infinity;
  for (const summary of summaries) {
    // Omit the date when any displayed row lacks a summary.
    if (!summary) return;
    latest = Math.max(latest, Date.parse(summary.latestMessageAt));
  }
  if (Number.isFinite(latest)) return { iso: new Date(latest).toISOString(), label: messageDate.format(latest) };
}
