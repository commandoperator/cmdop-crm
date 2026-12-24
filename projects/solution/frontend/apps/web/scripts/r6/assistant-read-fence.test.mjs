import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {assistantReadOperations,sourceOnlyAssistantRead} from '../../app/_lib/gateway/assistant-read-fence.mjs';
import {AssistantAccess} from '../../app/_lib/api/generated/models/assistantAccess.zod.ts';
import {AssistantThreadList} from '../../app/_lib/api/generated/models/assistantThreadList.zod.ts';
import {AssistantThread} from '../../app/_lib/api/generated/models/assistantThread.zod.ts';
import {AssistantEventPage} from '../../app/_lib/api/generated/models/assistantEventPage.zod.ts';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const actor='33333333-3333-4333-8333-333333333333';
const thread='44444444-4444-4444-8444-444444444444';
const run='55555555-5555-4555-8555-555555555555';
const other='99999999-9999-4999-8999-999999999999';
const selected=()=>({isAuthenticated:true,tenantId:tenant,projectId:project,
  principalId:actor,sessionVersion:'auth-session-v5'});
const granted=()=>({use:true,runner:'ready',engine:'claude'});
const receipt=()=>({tenantId:tenant,projectId:project,viewerId:actor,accessRevision:'r'.repeat(64)});
const signal=()=>new AbortController().signal;
const denied=state=>({state});
const output=request=>{
  if(request.operation==='threads')return {threads:[{
    id:thread,title:'Synthetic morning brief',engine:'claude',
    updatedAt:'2026-12-10T06:30:00+00:00',active:true,
  }]};
  if(request.operation==='thread')return {
    id:thread,title:'Synthetic morning brief',engine:'claude',
    runs:[{id:run,threadId:thread,question:'Who needs a reply?',
      state:'running',lastSeq:2,createdAt:'2026-12-10T06:30:00+00:00',approvals:[],events:[
        {seq:1,kind:'status',data:{state:'running'}},
        {seq:2,kind:'text.delta',data:{text:'Example answer'}},
      ]}],
  };
  if(request.operation==='events')return {runId:run,state:'running',lastSeq:3,
    events:[
      {seq:request.after+1,kind:'text.delta',data:{text:'Only this part'}},
    ]};
  throw Error('Unexpected operation');
};
function fixture(){
  let now=selected(), currentGrant=granted(),currentReceipt=receipt();
  const seen=[];
  const deps={
    current:async opts=>{seen.push('current');assert.equal(opts.cache,'no-store');return structuredClone(now);},
    receipt:async (scope,opts)=>{
      seen.push('receipt');assert.equal(scope.tenantId,tenant);
      assert.equal(opts.validation,'strict');return structuredClone(currentReceipt);
    },
    assistant:async (scope,opts)=>{
      seen.push('assistant');assert.equal(scope.projectId,project);
      assert.equal(opts.expectedStatus,200);return structuredClone(currentGrant);
    },
    read:async (scope,request,opts)=>{
      seen.push('read:'+request.operation);
      assert.equal(scope.principalId,actor);
      assert.equal(opts.expectedStatus,200);
      assert.equal(Object.hasOwn(opts,'origin'),false);
      return output(request);
    },
  };
  return {deps,seen,select:v=>now=v,grant:v=>currentGrant=v,
    receipt:v=>currentReceipt=v};
}
const readOps=[
  {operation:'access'},{operation:'threads'},
  {operation:'thread',threadId:thread},{operation:'events',runId:run,after:0},
];
const validOrder=(name)=>['current','receipt','assistant',
  ...(name==='access'?[]:['read:'+name]),'current','assistant','receipt'];

test('all four precisely defined Django reads use current scope, real grant and pre/post receipt',async()=>{
  assert.deepEqual(assistantReadOperations,['access','threads','thread','events']);
  for(const request of readOps){
    const f=fixture();
    const outcome=await sourceOnlyAssistantRead(selected(),request,signal(),f.deps);
    assert.equal(outcome.state,'ready',request.operation);
    assert.deepEqual(f.seen,validOrder(request.operation),request.operation);
    assert.equal(Object.isFrozen(outcome),true);
    if(request.operation==='access')assert.deepEqual(outcome.value,granted());
    else assert.deepEqual(outcome.value,output(request));
  }
});

test('typed source-only candidate pins exactly four generated Django GETs and Zod result schemas',()=>{
  const file=x=>readFileSync(new URL(x,import.meta.url),'utf8');
  const source=file('../../app/_workspace/assistant-read-candidate.ts');
  const generated=file('../../app/_lib/api/generated/endpoints/crm/crm.ts');
  for(const name of ['Access','Threads','Thread','Events']){
    assert.match(source,new RegExp('getCrmAssistant'+name+'Url'));
    assert.match(generated,new RegExp('export const getCrmAssistant'+name+'Url'));
    assert.match(source,new RegExp('schema: Assistant'+
      (name==='Threads'?'ThreadList':name==='Events'?'EventPage':name)));
  }
  assert.match(source,/method: 'GET'/);
  assert.match(source,/cache: 'no-store'/);
  assert.match(source,/validation: 'strict'/);
  assert.match(source,/expectedStatus: 200/);
  assert.match(source,/Number.isSafeInteger\(request.after\)/);
  assert.doesNotMatch(source,/djangoFetch\(|\bfetch\(|\.POST\(|\.PUT\(/);
  const schemas=[AssistantAccess,AssistantThreadList,AssistantThread,AssistantEventPage];
  for(let i=0;i<schemas.length;i++){
    const input=readOps[i].operation==='access'?granted():output(readOps[i]);
    assert.equal(schemas[i].safeParse(input).success,true,readOps[i].operation);
  }
  assert.match(generated,/\/apix\/crm\/tenants\/\$\{tenantId\}\/projects\/\$\{projectId\}\/assistant\/access\//);
  assert.match(generated,/\/apix\/crm\/tenants\/\$\{tenantId\}\/projects\/\$\{projectId\}\/assistant\/runs\//);
});

test('unverified, foreign or changed current browser login never leaks read results',async()=>{
  for(const change of [
    v=>{v.isAuthenticated=false;},
    v=>{v.sessionVersion='new-account-session';},
    v=>{v.tenantId=other;},
    v=>{v.projectId=other;},
    v=>{v.principalId=other;},
  ]){
    const f=fixture(),v=selected();change(v);f.select(v);
    const out=await sourceOnlyAssistantRead(selected(),readOps[1],signal(),f.deps);
    assert.deepEqual(out,denied('denied'));
    assert.deepEqual(f.seen,['current']);
  }
  for(const bad of [
    {...selected(),sessionVersion:''},
    {...selected(),tenantId:'not-a-uuid'},
    {...selected(),otherScope:true},
    {...selected(),isAuthenticated:false},
  ]){
    const f=fixture();
    assert.deepEqual(await sourceOnlyAssistantRead(bad,readOps[1],signal(),f.deps),denied('held'));
    assert.deepEqual(f.seen,[]);
  }
});

test('current assistant_use=false refuses history, but safe access may report the denied capability',async()=>{
  const f=fixture();
  f.grant({...granted(),use:false});
  assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[1],signal(),f.deps),
    denied('denied'));
  assert.deepEqual(f.seen,['current','receipt','assistant']);
  const g=fixture();g.grant({...granted(),use:false});
  const out=await sourceOnlyAssistantRead(selected(),readOps[0],signal(),g.deps);
  assert.deepEqual(out,{state:'ready',value:{...granted(),use:false}});
  assert.deepEqual(g.seen,validOrder('access'));
});

test('without a live CLI runner the current grant still permits read-only personal history',async()=>{
  const f=fixture();f.grant({use:true,runner:'unavailable',engine:null});
  const result=await sourceOnlyAssistantRead(selected(),readOps[1],signal(),f.deps);
  assert.equal(result.state,'ready');
  assert.deepEqual(f.seen,validOrder('threads'));
  assert.deepEqual(result.value.threads.map(x=>x.id),[thread]);
});

test('workspace actor, tenant and accessRevision are independent of assistant-use gate',async()=>{
  for(const wrong of [
    {...receipt(),viewerId:other},
    {...receipt(),projectId:other},
    {...receipt(),tenantId:other},
    {...receipt(),accessRevision:''},
  ]){
    const f=fixture();f.receipt(wrong);
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[1],signal(),f.deps),
      denied('denied'));
    assert.equal(f.seen.includes('read:threads'),false);
  }
});

test('revoke assistant_use or change workspace revision after read must not publish prior content',async()=>{
  for(const kind of ['grant','revision','actor','session']){
    const f=fixture();
    if(kind==='grant'){
      let n=0;
      f.deps.assistant=async()=>{f.seen.push('assistant');return {...granted(),use:++n===1};};
    }
    if(kind==='revision'){
      let n=0;
      f.deps.receipt=async()=>{f.seen.push('receipt');return {...receipt(),
        accessRevision:++n===1?'r'.repeat(64):'s'.repeat(64)};};
    }
    if(kind==='actor'){
      let n=0;
      f.deps.current=async()=>{f.seen.push('current');return {...selected(),
        principalId:++n===1?actor:other};};
    }
    if(kind==='session'){
      let n=0;
      f.deps.current=async()=>{f.seen.push('current');return {...selected(),
        sessionVersion:++n===1?'auth-session-v5':'new-session'};};
    }
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[2],signal(),f.deps),
      denied('denied'),kind);
    assert.equal(f.seen.includes('read:thread'),true);
  }
});

test('native thread and event identities cannot be replaced or crossed after scope checking',async()=>{
  for(const badRead of [
    ()=>({...output(readOps[2]),id:other}),
    ()=>({...output(readOps[2]),runs:[{...output(readOps[2]).runs[0],threadId:other}]}),
    ()=>({...output(readOps[2]),runs:[{...output(readOps[2]).runs[0],
      events:[{seq:1,kind:'text',data:{text:'first'}},{seq:3,kind:'text',data:{text:'skip'}}]}]}),
  ]){
    const f=fixture();
    f.deps.read=async()=>{f.seen.push('read:thread');return badRead();};
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[2],signal(),f.deps),
      denied('held'));
    assert.equal(f.seen.filter(x=>x==='current').length,1);
  }
  const invalid=[{runId:other,state:'running',lastSeq:2,events:[]},
    {runId:run,state:'answered',lastSeq:3,events:[{seq:2,kind:'done',data:{}}]},
    {runId:run,state:'running',lastSeq:-1,events:[]},
    {runId:run,state:'running',lastSeq:1,events:[{seq:1.4,kind:'text',data:{}}]}];
  for(const value of invalid){
    const f=fixture();f.deps.read=async()=>{f.seen.push('read:events');return value;};
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[3],signal(),f.deps),
      denied('held'));
  }
});

test('source-only scoped history rejects contradictory terminal state and done high-water',async()=>{
  const base=output(readOps[2]);
  const last={seq:3,kind:'done',data:{state:'answered'}};
  const completed={...base,runs:[{...base.runs[0],state:'answered',lastSeq:3,
    events:[...base.runs[0].events,last]}]};
  for(const changed of [
    x=>{x.runs[0].events[2]={seq:3,kind:'text',data:{text:'no done'}};},
    x=>{x.runs[0].events[2].data.state='failed';},
    x=>{x.runs[0].state='running';},
    x=>{x.runs[0].lastSeq=4;},
  ]){
    const f=fixture(),candidate=structuredClone(completed);changed(candidate);
    f.deps.read=async()=>candidate;
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[2],signal(),f.deps),
      denied('held'),JSON.stringify(candidate));
  }
  assert.equal((await sourceOnlyAssistantRead(selected(),readOps[2],signal(),{
    ...fixture().deps,read:async()=>completed,
  })).state,'ready');
  const short={...completed,runs:[{...completed.runs[0],
    events:completed.runs[0].events.slice(0,2)}]};
  assert.equal((await sourceOnlyAssistantRead(selected(),readOps[2],signal(),{
    ...fixture().deps,read:async()=>short,
  })).state,'ready','partial high-water prefix is not terminal evidence');
  const partial={...completed,runs:[{...completed.runs[0],lastSeq:12,
    events:completed.runs[0].events.slice(0,2)}]};
  assert.equal((await sourceOnlyAssistantRead(selected(),readOps[2],signal(),{
    ...fixture().deps,read:async()=>partial,
  })).state,'ready');
  for(const invalid of [
    {runId:run,state:'answered',lastSeq:3,events:[...completed.runs[0].events.slice(0,2),
      {seq:3,kind:'done',data:{state:'failed'}}]},
    {runId:run,state:'running',lastSeq:3,events:completed.runs[0].events},
  ]){
    const f=fixture();f.deps.read=async()=>invalid;
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[3],signal(),f.deps),
      denied('held'),JSON.stringify(invalid));
  }
});

test('native UTF-8 multiline and emoji questions remain readable; impossible oversized bytes refuse',async()=>{
  const allowed=[
    'Please review these two lines:\n1. Ask about the buyer\n2. Check the reply',
    'First line\r\nSecond line\twith an indent',
    '🦎'.repeat(4096), // Exactly the Django QUESTION_LIMIT (16 KiB UTF-8).
    '', // Approval continuation is intentionally blank in native runs.
  ];
  for(const question of allowed){
    const f=fixture(), threadValue=structuredClone(output(readOps[2]));
    threadValue.runs[0].question=question;
    f.deps.read=async()=>threadValue;
    const result=await sourceOnlyAssistantRead(selected(),readOps[2],signal(),f.deps);
    assert.equal(result.state,'ready',JSON.stringify(question).slice(0,90));
    assert.equal(result.value.runs[0].question,question);
  }
  const malformed=['🦎'.repeat(4097),'Forbidden\u0000prompt','Only\u007fcontrol','  \n  '];
  for(const question of malformed){
    const f=fixture(), threadValue=structuredClone(output(readOps[2]));
    threadValue.runs[0].question=question;
    f.deps.read=async()=>threadValue;
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[2],signal(),f.deps),
      denied('held'),JSON.stringify(question).slice(0,90));
  }
});

test('high-water larger than one limited event page is preserved without inferring terminal outcome',async()=>{
  const f=fixture();
  f.deps.read=async()=>({runId:run,state:'answered',lastSeq:50,
    events:[{seq:1,kind:'text.delta',data:{text:'a'}},{seq:2,kind:'text.delta',data:{text:'b'}}]});
  const out=await sourceOnlyAssistantRead(selected(),readOps[3],signal(),f.deps);
  assert.equal(out.state,'ready');
  assert.equal(out.value.lastSeq,50);
  assert.equal(out.value.events.length,2);
  // The source read does not invent a finished UI; a contiguous merge
  // holds the cursor at 2 and re-reads after seq 2 before announcing "done".
});

test('malformed selected operation, excess queries and foreign IDs cannot cause any fetch',async()=>{
  const invalid=[
    {operation:'unknown'}, {operation:'ask'}, {operation:'stop'},
    {operation:'thread',threadId:'../admin'}, {operation:'events',runId:run,after:-1},
    {operation:'events',runId:run,after:2.5}, {operation:'threads',after:0},
    {operation:'access',runId:run}, {operation:'thread',threadId:thread,runId:run},
    {operation:'events',runId:run,after:0,extra:true},
  ];
  for(const request of invalid){
    const f=fixture();
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),request,signal(),f.deps),
      denied('held'),JSON.stringify(request));
    assert.equal(f.seen.length,0);
  }
});

test('abort, absent read port and upstream 401/403/503 fail closed without optional retry',async()=>{
  const f=fixture(),c=new AbortController();c.abort();
  assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[1],c.signal,f.deps),
    denied('held'));
  assert.equal(f.seen.length,0);
  for(const deps of [undefined,{}, {...f.deps,receipt:undefined}, {...f.deps,read:null}]){
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[1],signal(),deps),
      denied('held'));
  }
  for(const [status,expected] of [[401,'denied'],[403,'denied'],[503,'unavailable']]){
    const p=fixture();
    p.deps.read=async()=>{throw Object.assign(new Error('blocked'),{statusCode:status});};
    assert.deepEqual(await sourceOnlyAssistantRead(selected(),readOps[1],signal(),p.deps),
      denied(expected));
  }
});

test('real Next route, browser-reads and mounted Sales/Web pages do not consume the source-only candidate',()=>{
  const file=x=>readFileSync(new URL(x,import.meta.url),'utf8');
  const route=file('../../app/api/apix/crm/[...path]/route.ts');
  const reads=file('../../app/_lib/gateway/browser-reads.ts');
  const web=file('../../app/_workspace/sales.tsx');
  for(const source of [route,reads,web])
    assert.doesNotMatch(source,/assistant-read-fence|assistant-read-candidate|sourceOnlyAssistantRead/);
  assert.match(route,/CRM_WEB_STAGE === 'integration'/);
  assert.match(route,/CRM_WEB_SALES_MUTATIONS === 'enabled'/);
  assert.doesNotMatch(reads,/getCrmAssistant(Access|Threads|Thread|Events)Url/);
});
