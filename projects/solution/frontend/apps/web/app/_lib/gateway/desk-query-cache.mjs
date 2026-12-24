/**
 * Desk reads (projects, mail settings, mail list, one opened conversation) in the ONE BaseApp
 * QueryClient. Same rules as the People/Sales/Today caches:
 *
 * - the key carries the non-secret principal and session VERSION, never a token;
 * - every key below a project also carries tenant and project;
 * - memory only: no persister, no localStorage, so a message body never leaves
 *   the tab and is dropped GC_MS after nobody shows it;
 * - sign-out or a new session removes the old identity's entries (frame.tsx),
 *   a refused project check removes that project's entries (projects.tsx).
 */
const ROOT=Object.freeze(['crm','desk','web']);
const THREAD_OPERATION = 'crmWorkspaceInboxThread';
export const DESK_LIST_STALE_MS=30_000;
export const DESK_LIST_REFRESH_MS=60_000; // the poller writes every five minutes
export const DESK_THREAD_STALE_MS=300_000; // an opened conversation changes rarely
export const DESK_GC_MS=600_000;
export const MORE_MAIL_PAGES=10;

function nonempty(value){
  return typeof value==='string'&&value.trim().length>0&&value.length<=256;
}
function identityPrefix(identity){
  if(!identity||!nonempty(identity.principalId)||
     !Number.isSafeInteger(identity.sessionVersion)||identity.sessionVersion<0)
    throw new TypeError('Current non-secret account/session epoch is required');
  return [...ROOT,identity.principalId,identity.sessionVersion];
}
function tenantPrefix(scope){
  if(!scope||!nonempty(scope.tenantId))throw new TypeError('Current tenant is required');
  return [...identityPrefix(scope),scope.tenantId];
}
function scopePrefix(scope){
  if(!scope||!nonempty(scope.projectId))throw new TypeError('Current project is required');
  return [...tenantPrefix(scope),scope.projectId];
}

/** One page of the tenant's projects; `after` is the page cursor or ''. */
export function deskProjectsKey(scope,after=''){
  if(typeof after!=='string'||after.length>256)throw new TypeError('Invalid project cursor');
  return [...tenantPrefix(scope),'crmWorkspaceInboxProjects',after];
}

// Every cursor page belongs to the last organization check. Remove only this session's project lists.
export function clearDeskProjectPages(client, identity) {
  const prefix = identityPrefix(identity);
  client.removeQueries({ queryKey: prefix, predicate: ({ queryKey }) =>
    queryKey.length === prefix.length + 3 && queryKey[prefix.length + 1] === 'crmWorkspaceInboxProjects' });
}

const projectPages = (client, identity) => {
  const prefix = identityPrefix(identity);
  return client.getQueryCache().findAll({ queryKey: prefix, predicate: ({ queryKey }) =>
    queryKey.length === prefix.length + 3 && queryKey[prefix.length + 1] === 'crmWorkspaceInboxProjects' });
};

/** Every project page of this session was read and allowed, and none is being read: the list on the screen can stay while access is checked again. */
export function deskProjectPagesSettled(client, identity) {
  const pages = projectPages(client, identity);
  return pages.some(page => page.isActive())
    && pages.every(({ state }) => state.data !== undefined && state.data !== null && state.fetchStatus === 'idle');
}

/** Access to the same organizations was confirmed: read the pages on the screen again and forget all others. */
export function renewDeskProjectPages(client, identity) {
  for (const page of projectPages(client, identity)) {
    if (page.isActive()) void client.invalidateQueries({ queryKey: page.queryKey, exact: true });
    else client.removeQueries({ queryKey: page.queryKey, exact: true });
  }
}

/** Synchronous header lookup. The previous session can still be in memory until the identity effect runs. */
export function cachedDeskProjectName(client, identity, projectId) {
  const prefix = identityPrefix(identity);
  let match = null;
  for (const { queryKey, state } of client.getQueryCache().findAll({ queryKey: prefix })) {
    const [tenantId, operation, cursor] = queryKey.slice(prefix.length);
    if (operation !== 'crmWorkspaceInboxProjects' || queryKey.length !== prefix.length + 3 ||
        !nonempty(tenantId) || typeof cursor !== 'string' || state.status !== 'success' || state.isInvalidated) continue;
    const page = state.data;
    if (page?.viewerId !== identity.principalId || page.tenantId !== tenantId || !Array.isArray(page.projects)) continue;
    const project = page.projects.find(row => row?.projectId === projectId);
    if (!project) continue;
    // The shell knows the project UUID before it knows the organization. Never guess between two tenants.
    if (match && match.tenantId !== tenantId) return null;
    if (!match || state.dataUpdatedAt > match.at) {
      match = { tenantId, name: nonempty(project.displayName) ? project.displayName : 'Unnamed project', at: state.dataUpdatedAt };
    }
  }
  return match?.name ?? null;
}

// A 200 on the project check can still remove one mailbox. Remember the exact grant across page visits.
export function deskAccessKey(scope){
  return [...scopePrefix(scope),'crmWorkspaceInboxAccess'];
}
export function deskMailSettingsKey(scope){
  return [...scopePrefix(scope),'crmWorkspaceMailSettings'];
}
export function deskMailThreadsKey(scope){
  return [...scopePrefix(scope),'crmWorkspaceInboxThreads'];
}
/** More of the same list: the newest `pages` pages, or the first page of a search. A refresh of the list key reaches these too. */
export function deskMoreMailKey(scope,pages,search){
  if(!Number.isSafeInteger(pages)||pages<1||pages>MORE_MAIL_PAGES||typeof search!=='string'||search.length>200)throw new TypeError('Invalid mail page');
  return [...deskMailThreadsKey(scope),pages,search];
}
export function deskMailThreadKey(scope,sourceId){
  if(!nonempty(sourceId))throw new TypeError('Invalid conversation');
  return [...scopePrefix(scope),THREAD_OPERATION,sourceId];
}

/** The accepted desk's queue: the obligations read of the project. */
export function deskObligationsKey(scope){
  return [...scopePrefix(scope),'crmWorkspaceObligations'];
}

/** The viewer's People grants in this project: only whether to offer "Add to People"; the server rechecks. */
export function deskPeopleAccessKey(scope){
  return [...scopePrefix(scope),'crmDirectoryAccess'];
}

/** A conversation the provider could not give now (busy, unavailable) is never kept as fresh. */
export function deskThreadStaleTime(data){
  return data&&data.state==='ready'?DESK_THREAD_STALE_MS:0;
}

// Settings can be the first page to learn about a refusal after leaving Inbox.
// The active observer owns its error and Retry. A refused workspace lookup
// supplies only the project UUID, before a tenant can be resolved.
export function clearInactiveDeskProject(client, scope) {
  if (!nonempty(scope.projectId)) throw new TypeError('Current project is required');
  const prefix = identityPrefix(scope);
  client.removeQueries({
    queryKey: scope.tenantId === null ? prefix : scopePrefix(scope),
    type: 'inactive',
    predicate: ({ queryKey }) => queryKey[prefix.length + 1] === scope.projectId,
  });
}

// A project lookup can fail before we know its tenant. Drop the matching picker pages
// too, including any still loading, so a late response cannot restore the project label.
export function clearDeniedDeskAccess(client, identity, projectId) {
  if (projectId !== null && !nonempty(projectId)) throw new TypeError('Expected a project or null');
  const prefix = identityPrefix(identity);
  client.removeQueries({
    queryKey: prefix, type: 'inactive',
    predicate: ({ queryKey, state }) => {
      const target = queryKey[prefix.length + 1];
      if (projectId === null || target === projectId) return true;
      if (target !== 'crmWorkspaceInboxProjects') return false;
      const projects = state.data?.projects;
      return state.fetchStatus !== 'idle' || !Array.isArray(projects) || projects.some(row => row?.projectId === projectId);
    },
  });
}

// A paused fetch resumes on reconnect even with refetchOnReconnect disabled.
// Cancel only this Inbox's paused work. The grant owner refreshes stale lists
// and the reader can resume the selected conversation after that check.
export function cancelPausedInboxReads(client, scope) {
  const prefix = scopePrefix(scope);
  const lists = [deskMailThreadsKey(scope), deskObligationsKey(scope), deskPeopleAccessKey(scope)];
  let selected;
  for (const query of client.getQueryCache().findAll({ queryKey: prefix, fetchStatus: 'paused' })) {
    const { queryKey } = query;
    const operation = queryKey[prefix.length];
    const body = operation === THREAD_OPERATION;
    if (!body && !lists.some(key => key.at(-1) === operation)) continue;
    if (body && query.isActive()) selected = queryKey.at(-1);
    const exact = { queryKey, exact: true };
    void client.cancelQueries(exact);
    if (!body) void client.invalidateQueries({ ...exact, refetchType: 'none' });
  }
  return selected;
}

/** A refused project check removes everything shown for that project. */
export async function purgeDeskScope(queryClient,scope){
  const queryKey=scopePrefix(scope);
  await queryClient.cancelQueries({queryKey});
  queryClient.removeQueries({queryKey});
}
/** Sign-out or a new session removes only the previous identity's entries. */
export async function purgeDeskIdentity(queryClient,identity){
  const queryKey=identityPrefix(identity);
  await queryClient.cancelQueries({queryKey});
  queryClient.removeQueries({queryKey});
}
