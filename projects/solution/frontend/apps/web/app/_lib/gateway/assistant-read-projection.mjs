/**
 * Product-owned, bounded, fail-closed read-only Assistant projection.
 *
 * The installed Django-CFG strict-v3 manifest validates exact path/method/query
 * and forwards the current Bearer only. Django is the actual actor/tenant/
 * project/assistant_use/owner grant authority. This boundary additionally
 * refuses foreign tenants, invalid JSON, overlong data and noncanonical event
 * cursors, strips ALL unreviewed/nested backend fields and raw error headers.
 *
 * Still gated by the owning ONE Next route's three default-OFF integration
 * switches. This alone is NOT a public API or CLI admission.
 */
import { isDeploymentProfile } from '../deployment-profile.mjs';
import { AssistantAccess } from '../api/generated/models/assistantAccess.zod.ts';
import { AssistantThreadList } from '../api/generated/models/assistantThreadList.zod.ts';
import { AssistantThread } from '../api/generated/models/assistantThread.zod.ts';
import { AssistantEventPage } from '../api/generated/models/assistantEventPage.zod.ts';
import { AssistantProposal } from '../api/generated/models/assistantProposal.zod.ts';
import { boundedJson } from './scoped-json-read.mjs';

const UUID=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const PATH=/^\/api\/apix\/crm\/tenants\/([^/]+)\/projects\/([^/]+)\/assistant\/(access|threads|threads\/([^/]+)|runs\/([^/]+)\/events|proposals\/([^/]+))\/$/;
const BEARER=/^Bearer [^\s,]+$/i;
const CONTROL=/[\u0000-\u001f\u007f]/;
const TEXT_CONTROL=/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/;
const OUT=Object.freeze({'Cache-Control':'private, no-store',Vary:'Authorization, Accept'});
export const ASSISTANT_READ_LIMITS=Object.freeze({
  access:4096,threads:32768,thread:262144,events:262144,proposal:65536,
});
export const ASSISTANT_READ_TIMEOUT_MS=3000;
const STATE=new Set(['running','answered','stopped','failed']);
const ENGINE=new Set(['claude','codex']);
const STATUS=new Set(['running','retrying']);
const DONE=new Set(['answered','stopped','failed']);
const ERRORS=new Set(['signed_out','refused_tool','engine','timeout','unavailable','output','limit']);
const PROPOSALS=new Set(['reply_draft','follow_up_date','stage_move','note']);
const EXACT_ERROR=Object.freeze({
  signed_out:'The server agent is signed out. An administrator signs it in on the server.',
  refused_tool:'The agent tried to use something outside the CRM\'s own tools, so the run was stopped.',
  engine:'The agent could not finish this answer. Retry, or edit the question.',
  timeout:'The agent took too long, so the run was stopped.',
  unavailable:'The assistant is not available here.',
  output:'The agent\'s output could not be read, so the run was stopped.',
  limit:'This answer reached its limit, so it was stopped. Ask a narrower question.',
});

const plain=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
const keys=(x,ks)=>Object.keys(x).length===ks.length&&
  ks.every(k=>Object.prototype.hasOwnProperty.call(x,k));
const text=(x,cap,allowBlank=false,multiline=false)=>typeof x==='string'&&
  [...x].length<=cap&&(allowBlank||x.trim().length>0)&&
  !(multiline?TEXT_CONTROL:CONTROL).test(x);
// Native ask() enforces 16 KiB of UTF-8, not JavaScript code units or
// Unicode codepoints. Preserve valid multi-line user questions and the
// blank continuation question, never broaden the accepted native contract.
const question=x=>text(x,16384,true,true)&&
  new TextEncoder().encode(x).length<=16*1024;
const int=(x,min,max)=>Number.isSafeInteger(x)&&x>=min&&x<=max;
const iso=x=>typeof x==='string'&&x.length<=90&&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(x)&&
  !Number.isNaN(Date.parse(x));
const unique=arr=>new Set(arr).size===arr.length;
const json=(payload,status,extra={})=>Response.json(payload,{status,
  headers:{...OUT,...extra}});
const deny=()=>json({detail:'Not found.'},404);
const auth=()=>json({detail:'Authentication required.'},401,{'WWW-Authenticate':'Bearer'});
const unavailable=()=>json({detail:'Assistant service unavailable.'},503);
const refuse=()=>json({detail:'Assistant unavailable.'},403);
const discard=r=>{void r?.body?.cancel().catch(()=>{});};

/** EXACT events.py schema, with names/data projected and provider detail rejected. */
export function projectAssistantEvent(raw){
  if(!plain(raw)||!int(raw.seq,1,999999999)||!text(raw.kind,64)||
      !plain(raw.data))return null;
  const d=raw.data;
  switch(raw.kind){
    case 'status':
      return keys(d,['state'])&&STATUS.has(d.state)
        ? {seq:raw.seq,kind:'status',data:{state:d.state}}:null;
    case 'text':case 'text.delta':
      return keys(d,['text'])&&text(d.text,100000,true,true)
        ? {seq:raw.seq,kind:raw.kind,data:{text:d.text}}:null;
    case 'step.started':
      return keys(d,['id','title'])&&text(d.id,64)&&text(d.title,1000)
        ? {seq:raw.seq,kind:raw.kind,data:{id:d.id,title:d.title}}:null;
    case 'step.finished':
      return keys(d,['id','ok'])&&text(d.id,64)&&typeof d.ok==='boolean'
        ? {seq:raw.seq,kind:raw.kind,data:{id:d.id,ok:d.ok}}:null;
    case 'approval.requested':
      return keys(d,['id','title','reason'])&&text(d.id,64)&&text(d.title,1000)&&
        text(d.reason,10000,true,true)
        ? {seq:raw.seq,kind:raw.kind,
          data:{id:d.id,title:d.title,reason:d.reason}}:null;
    case 'proposal':
      return keys(d,['id','kind','title','mixed'])&&text(d.id,64)&&PROPOSALS.has(d.kind)&&
        text(d.title,1000)&&typeof d.mixed==='boolean'
        ? {seq:raw.seq,kind:raw.kind,
          data:{id:d.id,kind:d.kind,title:d.title,mixed:d.mixed}}:null;
    case 'usage':
      return keys(d,['input_tokens','output_tokens'])&&
        int(d.input_tokens,0,2147483647)&&int(d.output_tokens,0,2147483647)
        ? {seq:raw.seq,kind:raw.kind,
          data:{input_tokens:d.input_tokens,output_tokens:d.output_tokens}}:null;
    case 'error':
      return keys(d,['code','message'])&&ERRORS.has(d.code)&&
        d.message===EXACT_ERROR[d.code]
        ? {seq:raw.seq,kind:raw.kind,
          data:{code:d.code,message:d.message}}:null;
    case 'done':
      return keys(d,['state'])&&DONE.has(d.state)
        ? {seq:raw.seq,kind:raw.kind,data:{state:d.state}}:null;
    default:return null;
  }
}

/** Verify a limited ordered page without pretending to have the whole run. */
function projectEvents(raw,after,lastSeq){
  if(!Array.isArray(raw)||raw.length>500||!int(after,0,999999999)||
     !int(lastSeq,0,999999999))return null;
  const output=[];
  let seq=after;
  for(const event of raw){
    const x=projectAssistantEvent(event);
    if(!x||x.seq!==seq+1||x.seq>lastSeq)return null;
    output.push(x);
    seq=x.seq;
  }
  return output;
}

/** Native _finish appends the matching `done` LAST, in the same transaction
 * that makes a run answered/stopped/failed. A capped page is only a PREFIX;
 * never require its terminal frame until that actual high-water is present.
 * Otherwise a forged or corrupted HTTP 200 could invent "answered" without
 * the one authoritative final event, or hide a contradictory final state.
 */
function coherentDone(state,lastSeq,events){
  if(DONE.has(state)&&lastSeq===0)return false;
  for(const e of events){
    if(e.kind==='done' && (!DONE.has(state)||e.data.state!==state||e.seq!==lastSeq))
      return false;
  }
  return !DONE.has(state)||events.length===0||events.at(-1).seq!==lastSeq||
    events.at(-1).kind==='done';
}

/** One run of a known conversation; `raw` has passed the generated shape. */
export function projectAssistantRun(r,threadId){
  if(!UUID.test(r.id)||r.threadId!==threadId||!STATE.has(r.state)||
     !question(r.question)||!iso(r.createdAt)||
     !int(r.lastSeq,0,999999999)||r.approvals.length>10)return null;
  const events=projectEvents(r.events,0,r.lastSeq);
  if(!events||!coherentDone(r.state,r.lastSeq,events))return null;
  const approvals=[];
  for(const x of r.approvals){
    if(!text(x.key,64)||!text(x.title,1000)||
       !(x.decision===null||x.decision==='allow'||x.decision==='deny'))return null;
    approvals.push({key:x.key,title:x.title,decision:x.decision});
  }
  return unique(approvals.map(x=>x.key))?{id:r.id,threadId,question:r.question,state:r.state,
    lastSeq:r.lastSeq,createdAt:r.createdAt,events,approvals}:null;
}

const GATE=new Set(['set','unknown','clear']);
const SOURCE=new Set(['contact','deal','lead','thread','obligations']);
const PAYLOAD=Object.freeze({
  reply_draft:p=>text(p.text,5000,false,true)&&GATE.has(p.do_not_contact)&&{text:p.text,do_not_contact:p.do_not_contact},
  note:p=>text(p.text,5000,false,true)&&{text:p.text},
  follow_up_date:p=>/^\d{4}-\d{2}-\d{2}$/.test(p.on)&&int(p.version,1,Number.MAX_SAFE_INTEGER)&&GATE.has(p.do_not_follow_up)&&
    {on:p.on,version:p.version,do_not_follow_up:p.do_not_follow_up},
  stage_move:p=>text(p.stage,64)&&text(p.evidence,2000,false,true)&&int(p.version,1,Number.MAX_SAFE_INTEGER)&&typeof p.final==='boolean'&&
    {stage:p.stage,evidence:p.evidence,version:p.version,final:p.final},
});
/** What the assistant prepared, exactly the fields of its kind, and which records its conversation read. */
function projectProposal(raw,selectedId){
  const p=AssistantProposal.safeParse(raw);
  if(!p.success||p.data.id!==selectedId||!UUID.test(p.data.runId)||!UUID.test(p.data.targetId)||
     !text(p.data.title,200)||!iso(p.data.createdAt))return null;
  const {id,runId,kind,title,targetKind,targetId,createdAt,payload:{mixed,sources,...own}}=p.data;
  const payload=PAYLOAD[kind](own);
  if(!payload||!keys(own,Object.keys(payload))||typeof mixed!=='boolean'||!Array.isArray(sources)||sources.length>1000||
     !sources.every(s=>plain(s)&&keys(s,['kind','id'])&&SOURCE.has(s.kind)&&(s.kind==='obligations'?s.id===null:UUID.test(s.id))))return null;
  return {id,runId,kind,title,targetKind,targetId,createdAt,
    payload:{...payload,mixed,sources:sources.map(s=>({kind:s.kind,id:s.id}))}};
}

/** Drop every unreviewed server field even if a Zod record allows it. */
export function projectAssistantRead(kind,raw,selectedId=null,after=0){
  if(!plain(raw))return null;
  if(kind==='access'){
    const p=AssistantAccess.safeParse(raw);
    if(!p.success||!(p.data.engine===null||ENGINE.has(p.data.engine))||
       (p.data.runner==='ready'&&p.data.engine===null)||
       (p.data.runner==='unavailable'&&p.data.engine!==null))return null;
    return {use:p.data.use,runner:p.data.runner,engine:p.data.engine};
  }
  if(kind==='threads'){
    const p=AssistantThreadList.safeParse(raw);
    if(!p.success||p.data.threads.length>50)return null;
    const threads=[],ids=[];
    for(const x of p.data.threads){
      if(!UUID.test(x.id)||!text(x.title,80)||!ENGINE.has(x.engine)||!iso(x.updatedAt))
        return null;
      ids.push(x.id);
      threads.push({id:x.id,title:x.title,engine:x.engine,updatedAt:x.updatedAt,active:x.active});
    }
    return unique(ids)?{threads}:null;
  }
  if(!UUID.test(selectedId??''))return null;
  if(kind==='proposal')return projectProposal(raw,selectedId);
  if(kind==='thread'){
    const p=AssistantThread.safeParse(raw);
    if(!p.success||p.data.id!==selectedId||!text(p.data.title,80)||
       !ENGINE.has(p.data.engine)||p.data.runs.length>20)return null;
    const runs=p.data.runs.map(r=>projectAssistantRun(r,selectedId));
    if(runs.some(r=>!r))return null;
    return unique(runs.map(r=>r.id))?{id:selectedId,title:p.data.title,engine:p.data.engine,runs}:null;
  }
  if(kind==='events'){
    const p=AssistantEventPage.safeParse(raw);
    if(!p.success||p.data.runId!==selectedId||!STATE.has(p.data.state)||
       !int(p.data.lastSeq,0,999999999)||after>p.data.lastSeq)return null;
    const events=projectEvents(p.data.events,after,p.data.lastSeq);
    return events&&coherentDone(p.data.state,p.data.lastSeq,events)
      ?{runId:selectedId,state:p.data.state,lastSeq:p.data.lastSeq,events}:null;
  }
  return null;
}

/** Return a physically bounded product-specific GET wrapper. */
export function createAssistantReadBoundary(handlers,options={}){
  if(typeof handlers?.GET!=='function')throw new TypeError('Strict reviewed GET required');
  // `proposals`: only a deployment with the whole assistant opens them; the integration gate keeps its four reads.
  const {profile,tenantId,proposals=false,limits=ASSISTANT_READ_LIMITS,
    responseTimeoutMs=ASSISTANT_READ_TIMEOUT_MS}=options;
  if(!isDeploymentProfile(profile)||!UUID.test(tenantId??''))
    throw new TypeError('Configured profile and canonical tenant required');
  if(!plain(limits)||Object.keys(ASSISTANT_READ_LIMITS).some(k=>
      !int(limits[k],256,ASSISTANT_READ_LIMITS[k]))||
      !int(responseTimeoutMs,1,5000))throw new TypeError('Assistant response cap invalid');
  return Object.freeze({async GET(request){
    let url;
    try{url=new URL(request.url);}catch{return deny();}
    if(request.method!=='GET'||url.hash||url.username||url.password)return deny();
    const match=PATH.exec(url.pathname);
    if(!match)return deny();
    const [,tenant,project,shape,threadId,runId,proposalId]=match;
    if(!UUID.test(tenant)||tenant!==tenantId||!UUID.test(project))return deny();
    const kind=shape==='access'?'access':shape==='threads'?'threads':
      threadId?'thread':proposalId?'proposal':'events';
    if(kind==='proposal'&&proposals!==true)return deny();
    const selectedId=threadId??runId??proposalId??null;
    if(selectedId!==null&&!UUID.test(selectedId))return deny();
    let after=0;
    if(kind==='events'){
      if(url.searchParams.size!==1||url.searchParams.getAll('after').length!==1)return deny();
      const raw=url.searchParams.get('after');
      if(!/^(?:0|[1-9][0-9]{0,8})$/.test(raw??''))return deny();
      after=Number(raw);
    }else if(url.search)return deny();
    const bearer=request.headers.get('Authorization');
    if(!bearer||!BEARER.test(bearer))return auth();
    let upstream;
    try{upstream=await handlers.GET(request);}catch{return unavailable();}
    if(upstream.status!==200)discard(upstream);
    if(upstream.status===401)return auth();
    if(upstream.status===403||upstream.status===404)return refuse();
    if(upstream.status===406)return json({detail:'JSON response required.'},406);
    if(upstream.status!==200)return unavailable();
    const payload=await boundedJson(upstream,request.signal,limits[kind],responseTimeoutMs);
    const projected=projectAssistantRead(kind,payload,selectedId,after);
    return projected?json(projected,200):unavailable();
  }});
}
