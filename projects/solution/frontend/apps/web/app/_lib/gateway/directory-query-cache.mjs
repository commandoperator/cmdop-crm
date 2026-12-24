/**
 * P1 People first-page pull cache for the ONE BaseApp QueryClient.
 *
 * Only an already freshly authorized reader may call readDirectoryListCached.
 * The DirectoryAccess grant is intentionally NOT cached and must be checked
 * before disclosing any cached list, on every route entry/filter change.
 *
 * No module-level QueryClient, cookie, bearer token or persistent browser
 * store. The identity key is a non-secret principal/session VERSION number.
 * Every independent SSR request owns its client; browser routes reuse BaseApp.
 */
import { onlineManager } from '@tanstack/react-query';

const ROOT=Object.freeze(['crm','directory','web']);
const STALE_MS=30_000; // Existing BaseApp default, not a new optimistic permission TTL.
const GC_MS=120_000; // Upper bound for inactive first-page lists.

function nonempty(value){
  return typeof value==='string'&&value.trim().length>0&&value.length<=256;
}
function identityPrefix(identity){
  if(!identity||!nonempty(identity.principalId)||
     !Number.isSafeInteger(identity.sessionVersion)||identity.sessionVersion<1)
    throw new TypeError('Current non-secret account/session epoch is required');
  return [...ROOT,identity.principalId,identity.sessionVersion];
}
function scopePrefix(scope){
  if(!scope||!nonempty(scope.tenantId)||!nonempty(scope.projectId))
    throw new TypeError('Current tenant and project are required');
  return [...identityPrefix(scope),scope.tenantId,scope.projectId];
}
/** Canonical, identity-bound, API-operation-keyed first page; no secret inputs. */
function listPrefix(scope,kind){
  if(kind!=='contact'&&kind!=='company')throw new TypeError('Unreviewed Directory kind');
  return [...scopePrefix(scope),'crmDirectoryList',kind];
}
export function directoryListKey(scope,kind,search=''){
  if(typeof search!=='string'||search.length>256)throw new TypeError('Invalid Directory filter');
  return [...listPrefix(scope,kind),search];
}
/** A committed sender can change every contact search. Drop stale pages and
 * detach in-flight reads before the Inbox can offer Open. Only a new grant
 * check in People may start a replacement request. */
export function retireContactLists(queryClient,scope){
  // The Desk can render without a cacheable directory session.
  if(scope.sessionVersion===0)return;
  queryClient.removeQueries({queryKey:listPrefix(scope,'contact')});
}
/**
 * Cache ONLY an ordinary completed DirectoryPage under an independently checked
 * current grant. TanStack signal belongs to the SHARED request, not to an
 * individual route's AbortController; cancel the old identity on auth change.
 */
export async function readDirectoryListCached(queryClient,scope,kind,search,load,{refresh=false,staleTime=STALE_MS}={}){
  const queryKey=directoryListKey(scope,kind,search);
  if(typeof load!=='function'||!Number.isSafeInteger(staleTime)||staleTime<0||staleTime>300_000)
    throw new TypeError('Invalid Directory query configuration');
  if(refresh){
    // Invalidation alone would reuse a pending first-page request from before the new grant.
    await queryClient.cancelQueries({queryKey,exact:true});
    await queryClient.invalidateQueries({queryKey,exact:true,refetchType:'none'});
  }
  return queryClient.fetchQuery({
    // A delayed grant may arrive after disconnect. Never queue an automatic
    // first-page read for later. People renews the grant on reconnect.
    queryKey,staleTime,gcTime:GC_MS,retry:false,networkMode:'always',
    queryFn:async({signal})=>{
      if(!onlineManager.isOnline())throw new Error('Directory connection interrupted');
      const page=await load(signal);
      if(!page||!Array.isArray(page.records)||page.records.some(record=>!record||record.kind!==kind))
        throw new Error('Invalid current Directory records');
      return page;
    },
  });
}
// The workspace can refuse the UUID before the DirectoryAccess request has a tenant.
export function clearDeniedDirectoryAccess(client, identity, projectId) {
  if (projectId !== null && !nonempty(projectId)) throw new TypeError('Expected a project or null');
  if (identity.sessionVersion === 0) return;
  const prefix = identityPrefix(identity);
  client.removeQueries({
    queryKey: prefix, type: 'inactive',
    predicate: ({ queryKey }) => projectId === null || queryKey[prefix.length + 1] === projectId,
  });
}

/** An actual 403 revokes this project even if another filter was cached. */
export async function purgeDirectoryScope(queryClient,scope){
  const queryKey=scopePrefix(scope);
  await queryClient.cancelQueries({queryKey});
  queryClient.removeQueries({queryKey});
}
/** Login/logout/new session retires only the previous identity's cache. */
export async function purgeDirectoryIdentity(queryClient,identity){
  const queryKey=identityPrefix(identity);
  await queryClient.cancelQueries({queryKey});
  queryClient.removeQueries({queryKey});
}
