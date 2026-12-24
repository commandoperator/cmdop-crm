/**
 * Only the current native project Today Obligations read may use BaseApp's
 * already mounted, request/browser-scoped QueryClient. NOT a permissions cache.
 * Django owns today's date, incomplete coverage, sources, due dates and rows:
 * preserve native response unchanged and never infer those facts from a clock.
 *
 * A caller must check current native WorkspaceInboxReceipt BEFORE and AFTER
 * every cache access, including a warm hit, and compare actor/tenant/project/
 * accessRevision; current receipt supplies the key generation, not a token.
 * Changed revisions cancel/remove older generations and logout retires only
 * the matching account+epoch. Manual Retry or window focus refetches.
 * Bounded 30s warm retention can be slightly stale on a server-day boundary;
 * the explicit focus/retry path forces the server and never assumes UTC day.
 */
const ROOT=Object.freeze(['crm','today','web']);
const STALE_MS=30_000;
const GC_MS=120_000;
const REVISION=/^[0-9a-f]{64}$/;

function nonblank(value,label){
  if(typeof value!=='string'||!value||value!==value.trim()||value.length>256)
    throw new TypeError(`Canonical ${label} required`);
  return value;
}
function identityPrefix(identity){
  if(!identity||!Number.isSafeInteger(identity.sessionVersion)||identity.sessionVersion<=0)
    throw new TypeError('Current positive session epoch required');
  return [...ROOT,nonblank(identity.principalId,'principal'),identity.sessionVersion];
}
function scopePrefix(scope){
  if(!scope)throw new TypeError('Current Today scope required');
  return [...identityPrefix(scope),nonblank(scope.tenantId,'tenant'),nonblank(scope.projectId,'project')];
}
function validRevision(revision){
  if(typeof revision!=='string'||!REVISION.test(revision))
    throw new TypeError('Current native accessRevision required');
  return revision;
}
function matches(key,prefix){
  return Array.isArray(key)&&key.length>=prefix.length&&prefix.every((v,i)=>key[i]===v);
}
export function todayQueryKey(scope,revision){
  return [...scopePrefix(scope),validRevision(revision),'crmWorkspaceObligations'];
}
function evictOldRevisions(q,scope,revision){
  const prefix=scopePrefix(scope);
  const old=query=>matches(query.queryKey,prefix)&&query.queryKey[7]!==revision;
  if(q.getQueryCache().findAll({predicate:old}).length===0)return null;
  return q.cancelQueries({predicate:old}).then(()=>q.removeQueries({predicate:old}));
}
/**
 * Data can only be native-Zod parsed Obligations with the backend's `today`.
 * No module-level QueryClient and no localStorage/sessionStorage persistence.
 * Multiple consumers share one TanStack query and its own abort signal.
 */
export async function readTodayCached(q,scope,revision,load,parse,
  {refresh=false,staleTime=STALE_MS}={}){
  const queryKey=todayQueryKey(scope,revision);
  if(typeof load!=='function'||typeof parse!=='function'||
     !Number.isSafeInteger(staleTime)||staleTime<0||staleTime>300_000)
    throw new TypeError('Invalid Today read cache parameters');
  const retiring=evictOldRevisions(q,scope,revision);
  if(retiring)await retiring;
  if(refresh)await q.invalidateQueries({queryKey,exact:true,refetchType:'none'});
  return q.fetchQuery({
    queryKey,staleTime,gcTime:GC_MS,retry:false,
    queryFn:async({signal})=>parse(await load(signal)),
  });
}
export async function purgeTodayScope(q,scope){
  const queryKey=scopePrefix(scope);
  await q.cancelQueries({queryKey});
  q.removeQueries({queryKey});
}
export async function purgeTodayIdentity(q,identity){
  const queryKey=identityPrefix(identity);
  await q.cancelQueries({queryKey});
  q.removeQueries({queryKey});
}
