/**
 * Sales first-page/Board warm navigation through ONE existing BaseApp QueryClient.
 * The native Django current actor, workspace receipt and Sales
 * grant MUST be freshly checked outside this helper on EVERY route entry,
 * regardless of staleTime or a warm hit. This is NOT an authorization cache.
 *
 * Every accepted page belongs to the *observed* 64-hex workspace access
 * revision as well as principal, session epoch, tenant and project. A newer
 * revision evicts the old generation before a cached page can be considered.
 * Selected Lead/Deal details, cursor pages, grants and mutations are excluded.
 * No global QueryClient, local/session storage or cookie/bearer persistence.
 */
const ROOT=Object.freeze(['crm','sales','web']);
const STALE_MS=30_000; // same warm window as existing BaseApp/People
const GC_MS=120_000; // narrow inactive private-data retention
const REVISION=/^[0-9a-f]{64}$/;
const STATUS=new Set(['all','new','contacted','qualified','not_now','spam']);
const PIPELINE=/^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$/;

function requiredString(value,label){
  if(typeof value!=='string'||value.trim()!==value||!value||value.length>256)
    throw new TypeError(`Missing canonical ${label}`);
  return value;
}
function identityPrefix(identity){
  if(!identity||!Number.isSafeInteger(identity.sessionVersion)||identity.sessionVersion<1)
    throw new TypeError('Current session epoch required for Sales cache');
  return [...ROOT,requiredString(identity.principalId,'principal'),identity.sessionVersion];
}
function scopePrefix(scope){
  if(!scope)throw new TypeError('Current Sales scope required');
  return [...identityPrefix(scope),requiredString(scope.tenantId,'tenant'),requiredString(scope.projectId,'project')];
}
function nativeRevision(revision){
  if(typeof revision!=='string'||!REVISION.test(revision))
    throw new TypeError('Current native workspace access revision required');
  return revision;
}
export function salesListKey(scope,kind,status,revision){
  const prefix=scopePrefix(scope);
  const generation=nativeRevision(revision);
  if(kind==='board'){
    // The first configured pipeline, or one reviewed pipeline key; never a free-form filter.
    if(status===undefined)return [...prefix,generation,'crmReviewedSalesBoard'];
    if(typeof status!=='string'||!PIPELINE.test(status))throw new TypeError('Board never accepts a free-form filter');
    return [...prefix,generation,'crmReviewedSalesBoard',status];
  }
  if(kind==='leads'){
    if(!STATUS.has(status))throw new TypeError('Unreviewed lead filter');
    return [...prefix,generation,'crmReviewedSalesLeads',status];
  }
  throw new TypeError('Only first Leads and current Sales Board may be cached');
}
function hasPrefix(key,prefix){
  return Array.isArray(key)&&key.length>=prefix.length&&
    prefix.every((value,i)=>key[i]===value);
}
/** Cancel all old privilege generations for this *exact* scoped identity. */
function evictOldGenerations(queryClient,scope,revision){
  const prefix=scopePrefix(scope);
  const stale=query=>hasPrefix(query.queryKey,prefix)&&query.queryKey[7]!==revision;
  if(queryClient.getQueryCache().findAll({predicate:stale}).length===0)return null;
  return queryClient.cancelQueries({predicate:stale}).then(()=>{
    queryClient.removeQueries({predicate:stale});
  });
}
/**
 * Caller must provide a generated LeadPage/Board parser and a fresh grant/
 * workspace-receipt wrapper. The load receives TanStack's SHARED AbortSignal
 * to avoid aborting another observer during SPA route unmount.
 */
export async function readSalesListCached(queryClient,scope,kind,status,revision,load,parse,
  {refresh=false,staleTime=STALE_MS}={}){
  const queryKey=salesListKey(scope,kind,status,revision);
  if(typeof load!=='function'||typeof parse!=='function'||
      !Number.isSafeInteger(staleTime)||staleTime<0||staleTime>300_000)
    throw new TypeError('Invalid guarded Sales cache operation');
  const evict=evictOldGenerations(queryClient,scope,revision);
  if(evict)await evict;
  if(refresh)await queryClient.invalidateQueries({queryKey,exact:true,refetchType:'none'});
  return queryClient.fetchQuery({
    queryKey,staleTime,gcTime:GC_MS,retry:false,
    queryFn:async({signal})=>parse(await load(signal)),
  });
}
/** Current project grant refused/revoked: no prior lists remain observable. */
export async function purgeSalesScope(queryClient,scope){
  const queryKey=scopePrefix(scope);
  await queryClient.cancelQueries({queryKey});
  queryClient.removeQueries({queryKey});
}
/** Logout/account switch/session epoch rotation: retire *only old* namespace. */
export async function purgeSalesIdentity(queryClient,identity){
  const queryKey=identityPrefix(identity);
  await queryClient.cancelQueries({queryKey});
  queryClient.removeQueries({queryKey});
}
