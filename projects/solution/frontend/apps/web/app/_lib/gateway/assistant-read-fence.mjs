/**
 * One current signed-in actor/project/session, one
 * WorkspaceInbox receipt, one Django assistant_use grant, narrow read and
 * post-read revalidation. Does NOT add an API route, JWT, fetch, staff/MCP,
 * paid CLI/model, command or browser send. All ports are injected synthetic
 * functions until an independently admitted Django/Next host exists.
 *
 * Django stays the authority for JWT, directory read, assistant_use,
 * owner-bound thread/run selection, current account membership and revocation.
 */
const UUID=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const own=(x,k)=>Object.prototype.hasOwnProperty.call(x,k);
const plain=x=>x!==null&&typeof x==='object'&&!Array.isArray(x)&&
  [Object.prototype,null].includes(Object.getPrototypeOf(x));
const safeText=(x,max=256)=>typeof x==='string'&&x.trim()&&x.length<=max&&
  !/[\u0000-\u001f\u007f]/.test(x);
// Django ask() permits internal tabs/newlines and caps actual UTF-8 bytes
// at 16 KiB; a continuation after Allow once can have an empty question.
const safeQuestion=x=>typeof x==='string'&&
  (x===''||x.trim().length>0)&&
  !/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(x)&&
  new TextEncoder().encode(x).length<=16*1024;
const ENGINE=new Set(['claude','codex']);
const STATE=new Set(['running','answered','stopped','failed']);
const READ=new Set(['access','threads','thread','events']);
const result=state=>Object.freeze({state});
const opts=signal=>Object.freeze({
  signal,cache:'no-store',validation:'strict',expectedStatus:200,
});

function selected(value){
  if(!plain(value)||value.isAuthenticated!==true||
      !UUID.test(value.tenantId)||!UUID.test(value.projectId)||
      !safeText(value.principalId,128)||!safeText(value.sessionVersion,256)||
      Object.keys(value).some(k=>!['isAuthenticated','tenantId','projectId',
        'principalId','sessionVersion'].includes(k)))return null;
  return Object.freeze({
    isAuthenticated:true,tenantId:value.tenantId,projectId:value.projectId,
    principalId:value.principalId,sessionVersion:value.sessionVersion,
  });
}

function readSpec(request){
  if(!plain(request)||!READ.has(request.operation)||
      Object.keys(request).some(k=>!['operation','threadId','runId','after'].includes(k)))
    return null;
  const {operation,threadId,runId,after}=request;
  if(operation==='access'||operation==='threads'){
    if(own(request,'threadId')||own(request,'runId')||own(request,'after'))return null;
  }else if(operation==='thread'){
    if(!UUID.test(threadId)||own(request,'runId')||own(request,'after'))return null;
  }else if(operation==='events'){
    if(!UUID.test(runId)||own(request,'threadId')||
        !Number.isSafeInteger(after)||after<0||after>999999999)return null;
  }
  return Object.freeze({operation,...(operation==='thread'?{threadId}:{}),
    ...(operation==='events'?{runId,after}:{})});
}

function readReceipt(value,scope){
  return plain(value)&&value.tenantId===scope.tenantId&&
    value.projectId===scope.projectId&&value.viewerId===scope.principalId&&
    safeText(value.accessRevision,256);
}
function grant(value){
  return plain(value)&&typeof value.use==='boolean'&&
    ['ready','unavailable'].includes(value.runner)&&
    (value.engine===null||ENGINE.has(value.engine))&&
    (value.runner==='ready'?value.engine!==null:value.engine===null);
}
function stableScope(a,b){
  return Boolean(a&&b&&Object.keys(a).every(k=>a[k]===b[k]));
}
function consistentAccess(a,b){
  return Boolean(grant(a)&&grant(b)&&a.use===b.use&&
    a.runner===b.runner&&a.engine===b.engine);
}
function validEvent(e){
  return plain(e)&&Number.isSafeInteger(e.seq)&&e.seq>=1&&
    safeText(e.kind,128)&&plain(e.data);
}
/** Native finished runs must have one final done event at lastSeq.
 * A capped/partial page may not yet include it; never invent completion.
 * Applied independently of the Next response projector because the read
 * fence is also exercised through directly injected synthetic read ports.
 */
function coherentDone(state,lastSeq,events){
  if(state!=='running'&&lastSeq===0)return false;
  for(const e of events){
    if(e.kind==='done' && (state==='running'||e.data?.state!==state||e.seq!==lastSeq))
      return false;
  }
  return state==='running'||events.length===0||events.at(-1).seq!==lastSeq||
    events.at(-1).kind==='done';
}
function validRun(r,threadId){
  if(!plain(r)||!UUID.test(r.id)||r.threadId!==threadId||
      !safeQuestion(r.question)||
      !STATE.has(r.state)||!Number.isSafeInteger(r.lastSeq)||r.lastSeq<0||
      !Array.isArray(r.events)||r.events.length>500)return false;
  let prev=0;
  for(const e of r.events){
    if(!validEvent(e)||e.seq!==prev+1||e.seq>r.lastSeq)return false;
    prev=e.seq;
  }
  return coherentDone(r.state,r.lastSeq,r.events);
}
function validatedRead(spec,value){
  if(!plain(value))return false;
  if(spec.operation==='threads'){
    if(!Array.isArray(value.threads)||value.threads.length>50)return false;
    const ids=new Set();
    for(const thread of value.threads){
      if(!plain(thread)||!UUID.test(thread.id)||ids.has(thread.id)||
          !safeText(thread.title,256)||!ENGINE.has(thread.engine)||
          !safeText(thread.updatedAt,90)||Number.isNaN(Date.parse(thread.updatedAt))||
          typeof thread.active!=='boolean')return false;
      ids.add(thread.id);
    }
    return true;
  }
  if(spec.operation==='thread'){
    if(value.id!==spec.threadId||!safeText(value.title,256)||
        !ENGINE.has(value.engine)||!Array.isArray(value.runs)||value.runs.length>20)
      return false;
    const ids=new Set();
    for(const run of value.runs){
      if(!validRun(run,value.id)||ids.has(run.id))return false;
      ids.add(run.id);
    }
    return true;
  }
  if(spec.operation==='events'){
    if(value.runId!==spec.runId||!STATE.has(value.state)||
        !Number.isSafeInteger(value.lastSeq)||value.lastSeq<0||
        !Array.isArray(value.events)||value.events.length>500)return false;
    // Backend emits contiguous events after N, but may return a limited
    // prefix while the overall run's lastSeq is ahead. Do not skip a hole.
    let prev=spec.after;
    for(const e of value.events){
      if(!validEvent(e)||e.seq!==prev+1||e.seq>value.lastSeq)return false;
      prev=e.seq;
    }
    return coherentDone(value.state,value.lastSeq,value.events);
  }
  return false;
}

/**
 * One read is allowed per call. Caller input is not authorization; deps.current
 * MUST return the actual current browser session/selected project, deps.receipt
 * and deps.assistant MUST read Django's current scoped grants, and deps.read
 * MUST dispatch ONLY the four selected generated GETs, with strict Zod.
 *
 * Success never escapes if project, actor, session, accessRevision or the
 * current assistant use/runner/engine changes during an asynchronous read.
 */
export async function sourceOnlyAssistantRead(scopeInput,request,signal,deps){
  const scope=selected(scopeInput),spec=readSpec(request);
  if(!scope||!spec||!signal||signal.aborted||!deps||
      ['current','receipt','assistant','read'].some(k=>typeof deps[k]!=='function'))
    return result('held');
  const options=opts(signal);
  try{
    const actual=selected(await deps.current(options));
    if(signal.aborted||!stableScope(scope,actual))return result('denied');
    const before=await deps.receipt(scope,options);
    if(signal.aborted||!readReceipt(before,scope))return result('denied');
    const allowed=await deps.assistant(scope,options);
    if(signal.aborted||!grant(allowed))return result('held');
    if(spec.operation!=='access'&&!allowed.use)return result('denied');
    let data;
    if(spec.operation==='access'){
      data={use:allowed.use,runner:allowed.runner,engine:allowed.engine};
    }else{
      data=await deps.read(scope,spec,options);
      if(signal.aborted||!validatedRead(spec,data))return result('held');
    }
    const current=selected(await deps.current(options));
    if(signal.aborted||!stableScope(scope,current))return result('denied');
    const afterGrant=await deps.assistant(scope,options);
    if(signal.aborted||!consistentAccess(allowed,afterGrant))return result('denied');
    const after=await deps.receipt(scope,options);
    if(signal.aborted||!readReceipt(after,scope)||
        after.accessRevision!==before.accessRevision)return result('denied');
    return Object.freeze({state:'ready',value:data});
  }catch(error){
    const status=error?.statusCode??error?.status;
    return result(status===401||status===403?'denied':'unavailable');
  }
}

export const assistantReadOperations=Object.freeze(['access','threads','thread','events']);
