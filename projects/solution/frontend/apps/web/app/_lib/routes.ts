/**
 * The ONLY CRM application-side route registry, declarative:
 * components consume these builders, never construct URL path parts.
 *
 * Framework-light: no React, Next router, auth data, network or browser state.
 * This is a routing ADDRESS only. It grants no view, current JWT, tenant,
 * project membership, Sales permission, assistant_use or outbound effects.
 */

const routeRoots = Object.freeze({
  home: '/',
  auth: '/auth',
  desk: '/desk',
  health: '/api/health', // diagnostic JSON endpoint, not a product page
} as const);

// Dynamic, shareable IDs in the ACTUAL currently deployed Next route tree.
// Do not silently accept path separators, dot segments, percent encodings,
// query injection or an arbitrary new domain as an addressed record.
const uuidPattern = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;

export function isCrmUuid(value: unknown): value is string {
  return typeof value === 'string' && uuidPattern.test(value);
}

function segment(value: string, label: string): string {
  if (!isCrmUuid(value)) throw new TypeError(`Invalid ${label} route identifier`);
  return encodeURIComponent(value);
}

function afterQuery(after?: string): string {
  if (after === undefined) return '';
  if (!isCrmUuid(after)) throw new TypeError('Invalid inquiry cursor');
  const query = new URLSearchParams({ after });
  return `?${query}`;
}

/** Only panes wired to the hosted mail read can appear in a saved Settings URL. */
type MailSettingsPane = 'mailbox' | 'team' | 'sending' | 'scheme' | 'stages' | 'choices' | 'sources' | 'changes';
const settingsPanes: readonly unknown[] = ['mailbox', 'team', 'sending', 'scheme', 'stages', 'choices', 'sources', 'changes'];
export function isMailSettingsPane(value: unknown): value is MailSettingsPane {
  return settingsPanes.includes(value);
}

export function mailSettingsPane(params: URLSearchParams): MailSettingsPane | undefined {
  const pane = params.get('pane');
  return params.size === 1 && isMailSettingsPane(pane) ? pane : undefined;
}

type MailQueue = 'reply' | 'waiting' | 'all';
export function mailQueue(value: string | null | undefined): MailQueue {
  return value === 'waiting' || value === 'all' ? value : 'reply';
}

/** Route patterns match the **existing** page.tsx files, not future ideas. */
export const crmRoutePatterns = Object.freeze({
  home: '/',
  auth: '/auth',
  projects: '/desk',
  inbox: '/desk/[projectId]',
  inquiry: '/desk/[projectId]/inquiries/[sourceId]',
  people: '/desk/[projectId]/people',
  settings: '/desk/[projectId]/settings',
  menu: '/desk/[projectId]/menu',
  today: '/desk/[projectId]/today',
  calls: '/desk/[projectId]/calls',
  salesLeads: '/desk/[projectId]/sales/leads',
  salesPipeline: '/desk/[projectId]/sales/pipeline',
  salesDeal: '/desk/[projectId]/sales/deals/[dealId]',
  /** A section the deployment ships itself; its addresses come from `consumerHref`. */
  consumerSection: '/desk/[projectId]/ext/[module]/[[...rest]]',
} as const);
export type CrmRouteId = keyof typeof crmRoutePatterns;

/** Typed route path builders. A filter is a query, a subject is a segment. */
export const crmPaths = Object.freeze({
  home: () => routeRoots.home,
  auth: () => routeRoots.auth,
  health: () => routeRoots.health,
  projects: () => routeRoots.desk,
  inbox: (projectId: string, after?: string) =>
    `${routeRoots.desk}/${segment(projectId, 'project')}${afterQuery(after)}`,
  /** One opened mail conversation in the project inbox: a query, so the inbox stays the same page. */
  mailThread: (projectId: string, sourceId: string, queue: MailQueue = 'reply') => {
    if (mailQueue(queue) !== queue) throw new TypeError('Invalid mail queue');
    const query = new URLSearchParams();
    if (queue !== 'reply') query.set('queue', queue);
    query.set('thread', segment(sourceId, 'conversation'));
    return `${routeRoots.desk}/${segment(projectId, 'project')}?${query}`;
  },
  inquiry: (projectId: string, sourceId: string, after?: string) =>
    `${routeRoots.desk}/${segment(projectId, 'project')}/inquiries/${segment(sourceId, 'inquiry')}${afterQuery(after)}`,
  people: (projectId: string) => `${routeRoots.desk}/${segment(projectId, 'project')}/people`,
  /** A Desk queue : a filter, so a query on the inbox; the default queue has none. */
  deskQueue: (projectId: string, queue: 'reply' | 'waiting' | 'all' | 'brief' | 'ready' | 'follow_ups' | 'new_leads' | 'held') => queue === 'reply'
    ? `${routeRoots.desk}/${segment(projectId, 'project')}`
    : `${routeRoots.desk}/${segment(projectId, 'project')}?${new URLSearchParams({ queue })}`,
  /** A People view : Contacts is the default page, Companies a query on it. */
  peopleKind: (projectId: string, kind: 'contact' | 'company') => kind === 'contact'
    ? `${routeRoots.desk}/${segment(projectId, 'project')}/people`
    : `${routeRoots.desk}/${segment(projectId, 'project')}/people?${new URLSearchParams({ kind })}`,
  /** One person in People of the project (a mail sender's contact): a query, so People stays one page. */
  person: (projectId: string, contactId: string) =>
    `${routeRoots.desk}/${segment(projectId, 'project')}/people?${new URLSearchParams({ contact: segment(contactId, 'contact') })}`,
  company: (projectId: string, companyId: string) =>
    `${routeRoots.desk}/${segment(projectId, 'project')}/people?${new URLSearchParams({ kind: 'company', company: segment(companyId, 'company') })}`,
  settings: (projectId: string, pane?: MailSettingsPane) => {
    const path = `${routeRoots.desk}/${segment(projectId, 'project')}/settings`;
    if (pane === undefined) return path;
    if (!isMailSettingsPane(pane)) throw new TypeError('Invalid mail settings pane');
    return path + '?' + new URLSearchParams({ pane });
  },
  /** The phone's sidebar step as its own address: Back from any list goes here. */
  menu: (projectId: string) => `${routeRoots.desk}/${segment(projectId, 'project')}/menu`,
  today: (projectId: string) => `${routeRoots.desk}/${segment(projectId, 'project')}/today`,
  /** A Calls queue: a filter, so a query on the Calls page; Live has none. */
  callsQueue: (projectId: string, queue: 'live' | 'follow-up' | 'all') => queue === 'live'
    ? `${routeRoots.desk}/${segment(projectId, 'project')}/calls`
    : `${routeRoots.desk}/${segment(projectId, 'project')}/calls?${new URLSearchParams({ queue })}`,
  /** One call in the list of all calls. */
  call: (projectId: string, callId: string) =>
    `${routeRoots.desk}/${segment(projectId, 'project')}/calls?${new URLSearchParams({ queue: 'all', call: segment(callId, 'call') })}`,
  salesLeads: (projectId: string) => `${routeRoots.desk}/${segment(projectId, 'project')}/sales/leads`,
  salesPipeline: (projectId: string) => `${routeRoots.desk}/${segment(projectId, 'project')}/sales/pipeline`,
  salesDeal: (projectId: string, dealId: string) =>
    `${routeRoots.desk}/${segment(projectId, 'project')}/sales/deals/${segment(dealId, 'deal')}`,
});

/** Restore only canonical links to the project's read-only pages after Google sign-in. */
export function savedWorkspacePath(saved: unknown): string | null {
  const prefix = crmPaths.projects() + '/';
  if (typeof saved !== 'string' || !saved.startsWith(prefix)) return null;
  const [address = '', query] = saved.split('?');
  const [projectId] = address.slice(prefix.length).split('/');
  if (!isCrmUuid(projectId)) return null;
  const params = new URLSearchParams(query);
  if (address === crmPaths.settings(projectId)) {
    const path = crmPaths.settings(projectId, mailSettingsPane(params));
    return path === saved ? path : null;
  }
  if (address === crmPaths.people(projectId)) {
    const kind = params.get('kind') === 'company' ? 'company' : 'contact';
    const id = params.get(kind);
    const path = !isCrmUuid(id) ? crmPaths.peopleKind(projectId, kind)
      : kind === 'company' ? crmPaths.company(projectId, id) : crmPaths.person(projectId, id);
    return path === saved ? path : null;
  }
  if (saved === crmPaths.deskQueue(projectId, 'brief')) return saved;
  const queue = mailQueue(params.get('queue'));
  const thread = params.get('thread');
  const path = isCrmUuid(thread) ? crmPaths.mailThread(projectId, thread, queue) : crmPaths.deskQueue(projectId, queue);
  return path === saved ? path : null;
}

/** Shared, typed address/name pairs for current local menus. */
export const crmNavigation = Object.freeze({
  projects: { route: 'projects', label: 'All projects' },
  inbox: { route: 'inbox', label: 'Back to inbox' },
  today: { route: 'today', label: 'Today' },
  people: { route: 'people', label: 'People' },
  salesLeads: { route: 'salesLeads', label: 'Leads' },
  salesPipeline: { route: 'salesPipeline', label: 'Pipeline' },
} as const satisfies Record<string, { route: CrmRouteId; label: string }>);
