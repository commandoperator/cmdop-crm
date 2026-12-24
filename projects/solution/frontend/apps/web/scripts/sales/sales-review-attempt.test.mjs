import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import { QueryClient } from '@tanstack/react-query';
import { salesListKey } from '../../app/_lib/gateway/sales-query-cache.mjs';
import { todayQueryKey } from '../../app/_lib/gateway/today-query-cache.mjs';
import { directoryListKey } from '../../app/_lib/gateway/directory-query-cache.mjs';
import {createSourceOnlySalesReviewAttempt} from '../../app/_lib/gateway/sales-review-attempt.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const actor='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';
const command='55555555-5555-4555-8555-555555555555';
const session='source-only-session-version-2';

const seed=()=>({
  selection:{
    isAuthenticated:true,sessionVersion:session,
    scope:{tenantId:tenant,projectId:project,principalId:actor},
    target:{entity:'deal',id:deal,version:7},
    facts:{
      projectId:project,projectName:'Example Realty · Buyers',
      actorId:actor,actorName:'Alex · advisor',
      recordId:deal,recordName:'Synthetic opportunity',
      expectedVersion:7,operationId:'crm_sales_deal_stage',
      operationName:'Change opportunity stage',
      before:'Viewing',after:'Offer',
      evidence:'Offer approved after synthetic client call',
      finalStage:false,
    },
    stageKeys:{from:'viewing',to:'offer'},
    stageOutcomes:{from:'open',to:'open'},
  },
  body:{
    commandId:command,expectedVersion:7,
    stage:'offer',evidence:'Offer approved after synthetic client call',confirmFinal:false,
  },
});
const signal=()=>new AbortController().signal;
const clone=v=>structuredClone(v);
const state=x=>({state:x});
const defaultReceipt=()=>({tenantId:tenant,projectId:project,viewerId:actor,accessRevision:'a'.repeat(64)});
const defaultGrant=()=>({read:true,change:true,final:false});

function fixture(){
  const seen=[];
  let recordVersion=7;
  let recordStage='viewing';
  let selected=seed().selection;
  const ports={
    current:async()=>{seen.push('current');return clone(selected);},
    receipt:async(scope,opts)=>{
      seen.push('receipt');
      assert.equal(scope.projectId,project);
      assert.equal(opts.validation,'strict');
      assert.equal(opts.cache,'no-store');
      return defaultReceipt();
    },
    sales:async(scope,opts)=>{
      seen.push('sales');
      assert.equal(scope.tenantId,tenant);
      assert.equal(opts.expectedStatus,200);
      return defaultGrant();
    },
    record:async(scope,target,opts)=>{
      seen.push('record');
      assert.equal(target.id,deal);
      assert.equal(opts.cache,'no-store');
      return {id:deal,version:recordVersion,stage:recordStage,outcome:'open'};
    },
    submit:async(payload,opts)=>{
      seen.push('submit');
      assert.equal(opts.cache,'no-store');
      assert.equal(payload.operationId,'crm_sales_deal_stage');
      assert.equal(payload.scope.principalId,actor);
      assert.deepEqual(payload.body,seed().body);
      assert.equal(Object.isFrozen(payload.body),true);
      assert.equal(Object.isFrozen(payload.scope),true);
      recordVersion++;
      recordStage='offer';
      return {status:200,body:{id:deal,version:recordVersion,stage:recordStage,outcome:'open'}};
    },
  };
  return {seen,ports,setSelection:x=>{selected=x;},
    setVersion:x=>{recordVersion=x;},setStage:x=>{recordStage=x;}};
}
const goodOrder=[
  'current','receipt','sales','record','receipt','sales','current','submit',
  'receipt','sales','record','current',
];

test('source-only UI intent passes exactly one command fence actor/JWT-grant/version-fenced nonfinal stage command',async()=>{
  const fixtureData=fixture();
  const run=createSourceOnlySalesReviewAttempt();
  assert.deepEqual(await run(seed(),signal(),fixtureData.ports),{state:'verified',newVersion:8});
  assert.deepEqual(fixtureData.seen,goodOrder);
  assert.equal(fixtureData.seen.filter(x=>x==='submit').length,1);
  assert.deepEqual(await run(seed(),signal(),fixtureData.ports),state('held'));
  assert.equal(fixtureData.seen.filter(x=>x==='submit').length,1);
});

test('fails closed on absent/malformed scope, actor, receipt, version, exact human facts or body',async()=>{
  const invalid=[];
  for(const [place,key,value] of [
    ['selection','sessionVersion',''],
    ['selection','isAuthenticated',false],
    ['scope','projectId','ffffffff-ffff-4fff-8fff-ffffffffffff'],
    ['scope','principalId',''],
    ['target','version',0],
    ['target','entity','lead'],
    ['facts','projectId','ffffffff-ffff-4fff-8fff-ffffffffffff'],
    ['facts','actorId','ffffffff-ffff-4fff-8fff-ffffffffffff'],
    ['facts','recordId','ffffffff-ffff-4fff-8fff-ffffffffffff'],
    ['facts','expectedVersion',8],
    ['facts','operationId','crm_sales_deal_follow_up'],
    ['facts','finalStage',true],
    ['facts','evidence',''],
    ['facts','after',''],
    ['stageKeys','to','viewing'],
    ['stageOutcomes','to','won'],
    ['stageOutcomes','from','lost'],
    ['body','stage','contract'],
    ['body','expectedVersion',8],
    ['body','confirmFinal',true],
    ['body','evidence','Other human reason'],
    ['body','commandId','invalid'],
  ]){
    const x=seed();
    (place==='body'?x.body:place==='selection'?x.selection:x.selection[place])[key]=value;
    invalid.push(x);
  }
  {
    const x=seed();x.body.extra='open-ended provider command';invalid.push(x);
  }
  {
    const x=seed();x.selection.scope.otherTenant='fake';invalid.push(x);
  }
  {
    const x=seed();x.selection.target.changeId=17;invalid.push(x);
  }
  for(const item of invalid){
    const {seen,ports}=fixture();
    assert.deepEqual(await createSourceOnlySalesReviewAttempt()(item,signal(),ports),state('held'),
      JSON.stringify(item).slice(0,110));
    assert.equal(seen.length,0,'bad human source never reads or submits');
  }
});

test('every other Sales command and any claimed positive final-stage move waits for independent admission',async()=>{
  for(const kind of [
    'crm_sales_lead_status','crm_sales_lead_convert','crm_sales_deal_stage_undo','crm_sales_deal_follow_up',
  ]){
    const item=seed();item.selection.facts.operationId=kind;
    const {seen,ports}=fixture();
    assert.deepEqual(await createSourceOnlySalesReviewAttempt()(item,signal(),ports),state('held'));
    assert.deepEqual(seen,[]);
  }
  const item=seed();
  item.selection.facts.finalStage=true;
  item.selection.facts.after='Closed won';
  item.selection.stageKeys.to='closed_won';
  item.body.stage='closed_won';
  const {seen,ports}=fixture();
  ports.sales=async()=>({read:true,change:true,final:true});
  assert.deepEqual(await createSourceOnlySalesReviewAttempt()(item,signal(),ports),state('held'));
  assert.deepEqual(seen,[]);
});

test('live scope/selection drift before command fence preflight stops even a valid reviewed click',async()=>{
  for(const edit of [
    x=>{x.sessionVersion='new-session';},
    x=>{x.scope.principalId='ffffffff-ffff-4fff-8fff-ffffffffffff'; x.facts.actorId=x.scope.principalId;},
    x=>{x.scope.projectId='ffffffff-ffff-4fff-8fff-ffffffffffff';x.facts.projectId=x.scope.projectId;},
    x=>{x.target.version=8;x.facts.expectedVersion=8;},
    x=>{x.facts.after='Contract';x.stageKeys.to='contract';},
    x=>{x.facts.evidence='New human text';},
    x=>{x.isAuthenticated=false;},
  ]){
    const x=seed(),{seen,ports,setSelection}=fixture();
    const next=clone(x.selection);edit(next);setSelection(next);
    assert.deepEqual(await createSourceOnlySalesReviewAttempt()(x,signal(),ports),state('held'));
    assert.deepEqual(seen,['current']);
  }
});

test('actual command fence stale revision, revoked Sales grant and actor receipt refuse without submitting',async()=>{
  const cases=[
    ['stale', (f)=>f.setVersion(8), 'conflict'],
    ['grant', f=>{f.ports.sales=async()=>{f.seen.push('sales');return {read:true,change:false,final:false};};}, 'held'],
    ['viewer', f=>{f.ports.receipt=async()=>{f.seen.push('receipt');return {...defaultReceipt(),viewerId:'other'};};}, 'held'],
  ];
  for(const [label,adjust,expected] of cases){
    const f=fixture();adjust(f);
    assert.deepEqual(await createSourceOnlySalesReviewAttempt()(seed(),signal(),f.ports),state(expected),label);
    assert.equal(f.seen.includes('submit'),false);
  }
});

test('session switches during asynchronous command fence grants: final current check refuses without backend write',async()=>{
  const f=fixture(),input=seed();
  let unblock;const gate=new Promise(resolve=>{unblock=resolve;});
  const original=f.ports.receipt;
  let first=true;
  f.ports.receipt=async(...args)=>{
    if(first){first=false;await gate;}
    return original(...args);
  };
  const run=createSourceOnlySalesReviewAttempt();
  const pending=run(input,signal(),f.ports);
  // Second click cannot race with the first, even while JWT receipt awaits.
  assert.deepEqual(await run(input,signal(),f.ports),state('held'));
  const switched=clone(input.selection);
  switched.sessionVersion='other-active-session';
  f.setSelection(switched);
  unblock();
  assert.deepEqual(await pending,state('unconfirmed'));
  assert.equal(f.seen.filter(x=>x==='submit').length,0);
});

test('lost reply after a committed attempt returns unconfirmed, never submits twice',async()=>{
  const f=fixture(),run=createSourceOnlySalesReviewAttempt();
  f.ports.submit=async()=>{f.seen.push('submit');throw new Error('network died after commit');};
  assert.deepEqual(await run(seed(),signal(),f.ports),state('unconfirmed'));
  assert.deepEqual(await run(seed(),signal(),f.ports),state('held'));
  assert.equal(f.seen.filter(x=>x==='submit').length,1);
});

test('one opened Review refuses a fresh commandId for the same actor/project/record PRE-WRITE version after an unknown result',async()=>{
  const f=fixture(),run=createSourceOnlySalesReviewAttempt();
  f.ports.submit=async()=>{f.seen.push('submit');return {status:503};};
  assert.deepEqual(await run(seed(),signal(),f.ports),state('unconfirmed'));
  const changed=seed();
  changed.body.commandId='66666666-6666-4666-8666-666666666666';
  assert.deepEqual(await run(changed,signal(),f.ports),state('held'));
  assert.equal(f.seen.filter(x=>x==='submit').length,1,'a new commandId cannot restart an ambiguous Review');
});

test('changing human facts or sessionVersion cannot reopen that same prewrite record, but a verified newer revision can',async()=>{
  const f=fixture(),run=createSourceOnlySalesReviewAttempt();
  f.ports.submit=async()=>{f.seen.push('submit');return {status:503};};
  assert.deepEqual(await run(seed(),signal(),f.ports),state('unconfirmed'));

  const edited=seed();
  edited.selection.sessionVersion='new-session';
  edited.selection.facts.evidence='Changed after uncertain submission';
  edited.body.evidence=edited.selection.facts.evidence;
  edited.body.commandId='77777777-7777-4777-8777-777777777777';
  f.setSelection(clone(edited.selection));
  assert.deepEqual(await run(edited,signal(),f.ports),state('held'));
  assert.equal(f.seen.filter(x=>x==='submit').length,1);

  // Explicit new reviewed source revision can open a different transaction.
  const newer=clone(edited);
  newer.selection.target.version=8;
  newer.selection.facts.expectedVersion=8;
  newer.body.expectedVersion=8;
  newer.body.commandId='88888888-8888-4888-8888-888888888888';
  f.setVersion(8);
  f.setSelection(clone(newer.selection));
  assert.deepEqual(await run(newer,signal(),f.ports),state('unconfirmed'));
  assert.equal(f.seen.filter(x=>x==='submit').length,2);
});

test('actual upstream 409/401/403/503 are conservative and never retry the command',async()=>{
  for(const [status,expected] of [[409,'conflict'],[401,'denied'],[403,'denied'],[503,'unconfirmed']]){
    const f=fixture(),run=createSourceOnlySalesReviewAttempt();
    f.ports.submit=async()=>{f.seen.push('submit');return {status,body:{detail:'private'}};};
    assert.deepEqual(await run(seed(),signal(),f.ports),state(expected));
    assert.deepEqual(await run(seed(),signal(),f.ports),state('held'));
    assert.equal(f.seen.filter(x=>x==='submit').length,1);
  }
});

test('200 plus the right version is not verified when actual current Deal stage never changed',async()=>{
  const f=fixture(), run=createSourceOnlySalesReviewAttempt();
  let count=0;
  f.ports.record=async()=>{
    f.seen.push('record');
    return {id:deal,version:++count===1?7:8,stage:'viewing',outcome:'open'};
  };
  f.ports.submit=async()=>{
    f.seen.push('submit');
    return {status:200,body:{id:deal,version:8,stage:'offer',outcome:'open'}};
  };
  assert.deepEqual(await run(seed(),signal(),f.ports),state('unconfirmed'));
  assert.equal(f.seen.filter(x=>x==='submit').length,1);
});

test('200 with incorrect DealState stage or closed outcome is unconfirmed even when readback changed',async()=>{
  for(const invalid of [{stage:'other',outcome:'open'},{stage:'offer',outcome:'won'}]){
    const f=fixture(), run=createSourceOnlySalesReviewAttempt();
    f.ports.submit=async()=>{
      f.seen.push('submit');
      f.setVersion(8); f.setStage('offer'); // Genuine readback changed, but reply metadata is wrong.
      return {status:200,body:{id:deal,version:8,...invalid}};
    };
    assert.deepEqual(await run(seed(),signal(),f.ports),state('unconfirmed'));
    assert.equal(f.seen.filter(x=>x==='submit').length,1);
  }
});

test('wrong stage or terminal outcome before a human action is held without submitting',async()=>{
  for(const record of [{stage:'offer',outcome:'open'},{stage:'viewing',outcome:'won'}]){
    const f=fixture(),run=createSourceOnlySalesReviewAttempt();
    f.ports.record=async()=>{f.seen.push('record');return {id:deal,version:7,...record};};
    assert.deepEqual(await run(seed(),signal(),f.ports),state('held'));
    assert.equal(f.seen.includes('submit'),false);
  }
});

test('post-200 mismatch of current selected project/actor hides success despite committed readback',async()=>{
  const f=fixture(),input=seed();
  let callCount=0;
  f.ports.current=async()=>{
    f.seen.push('current');
    callCount++;
    if(callCount<3)return clone(input.selection);
    const switched=clone(input.selection);switched.sessionVersion='fresh-after-request';
    return switched;
  };
  const value=await createSourceOnlySalesReviewAttempt()(input,signal(),f.ports);
  assert.deepEqual(value,state('unconfirmed'));
  assert.equal(f.seen.filter(x=>x==='submit').length,1);
  assert.equal(callCount,3);
});

test('aborted click or missing authenticated-session dependency performs zero reads/writes',async()=>{
  const f=fixture(),controller=new AbortController();controller.abort();
  assert.deepEqual(await createSourceOnlySalesReviewAttempt()(seed(),controller.signal,f.ports),state('held'));
  assert.deepEqual(f.seen,[]);
  for(const deps of [undefined,{}, {...f.ports,current:undefined}, {...f.ports,submit:undefined}]){
    assert.deepEqual(await createSourceOnlySalesReviewAttempt()(seed(),signal(),deps),state('held'));
  }
  assert.deepEqual(f.seen,[]);
});

test('original Web route, widget and read gateway import no source-only action adapter',()=>{
  const route=readFileSync(new URL('../../app/api/apix/crm/[...path]/route.ts',import.meta.url),'utf8');
  const pages=readFileSync(new URL('../../app/_workspace/sales.tsx',import.meta.url),'utf8');
  const reads=readFileSync(new URL('../../app/_lib/gateway/browser-reads.ts',import.meta.url),'utf8');
  for(const text of [route,pages,reads])
    assert.doesNotMatch(text,/sales-review-attempt|createSourceOnlySalesReviewAttempt/);
  assert.match(route,/CRM_WEB_STAGE === 'integration'/);
  assert.match(route,/CRM_WEB_SALES_MUTATIONS === 'enabled'/);
  assert.doesNotMatch(reads,/crm_sales_deal_stage\b|crm_sales_deal_follow_up\b/);
});

function cachedReview(f){
  const client=new QueryClient();
  const identity={tenantId:tenant,projectId:project,principalId:actor,sessionVersion:7};
  const scopes=[identity,
    {...identity,projectId:'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'},
    {...identity,principalId:'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'},
    {...identity,sessionVersion:8}];
  const sales=scope=>salesListKey(scope,'board',undefined,defaultReceipt().accessRevision);
  const today=scope=>todayQueryKey(scope,defaultReceipt().accessRevision);
  const people=scope=>directoryListKey(scope,'contact','');
  for(const scope of scopes)
    for(const key of [sales(scope),today(scope),people(scope)]) client.setQueryData(key,'cached');
  f.ports.currentCache=()=>({queryClient:client,identity});
  return {client,identity,scopes,sales,today,people};
}

test('only a reached submit evicts matching Sales and Today for every possible effect',async()=>{
  for(const [reply,expected] of [[200,'verified'],[503,'unconfirmed'],['lost','unconfirmed'],
    [409,'conflict'],[401,'denied'],[403,'denied'],['abort','unconfirmed']]){
    const f=fixture(),run=createSourceOnlySalesReviewAttempt(),controller=new AbortController();
    const {client,identity,scopes,sales,today,people}=cachedReview(f);
    const submit=f.ports.submit;
    f.ports.submit=async(...args)=>{
      assert.equal(client.getQueryData(sales(identity)),'cached','eviction starts after submit');
      if(reply===200)return submit(...args);
      f.seen.push('submit');
      if(reply==='lost')throw new Error('response lost');
      if(reply==='abort'){controller.abort();return {status:200};}
      return {status:reply};
    };
    try {
      assert.equal((await run(seed(),controller.signal,f.ports)).state,expected);
      assert.equal(client.getQueryData(sales(identity)),undefined);
      assert.equal(client.getQueryData(today(identity)),undefined);
      for(const scope of scopes)assert.equal(client.getQueryData(people(scope)),'cached');
      for(const scope of scopes.slice(1)){
        assert.equal(client.getQueryData(sales(scope)),'cached');
        assert.equal(client.getQueryData(today(scope)),'cached');
      }
      assert.deepEqual(await run(seed(),signal(),f.ports),state('held'));
      assert.equal(f.seen.filter(x=>x==='submit').length,1);
    } finally {client.clear();}
  }
});

test('preflight refusal, wrong selection, abort and invalid cache identity keep cached reads',async()=>{
  for(const reason of ['grant','wrong selection','abort','epoch','scope']){
    const f=fixture(),controller=new AbortController();
    const {client,identity,sales,today}=cachedReview(f);
    if(reason==='grant')f.ports.sales=async()=>({...defaultGrant(),change:false});
    if(reason==='wrong selection')f.setSelection({...seed().selection,sessionVersion:'old-review'});
    if(reason==='abort')controller.abort();
    if(reason==='epoch')f.ports.currentCache=()=>({queryClient:client,identity:{...identity,sessionVersion:session}});
    if(reason==='scope')f.ports.currentCache=()=>({queryClient:client,identity:{...identity,principalId:deal}});
    try {
      assert.deepEqual(await createSourceOnlySalesReviewAttempt()(seed(),controller.signal,f.ports),state('held'));
      assert.equal(f.seen.includes('submit'),false);
      assert.equal(client.getQueryData(sales(identity)),'cached');
      assert.equal(client.getQueryData(today(identity)),'cached');
    } finally {client.clear();}
  }
});

test('a session rotation during submit evicts the captured epoch and leaves the new epoch intact',async()=>{
  const f=fixture();
  const {client,identity,scopes,sales,today}=cachedReview(f);
  const submit=f.ports.submit;
  f.ports.submit=async(...args)=>{
    f.setSelection({...seed().selection,sessionVersion:'rotated'});
    f.ports.currentCache=()=>({queryClient:client,identity:scopes[3]});
    return submit(...args);
  };
  try {
    assert.deepEqual(await createSourceOnlySalesReviewAttempt()(seed(),signal(),f.ports),state('unconfirmed'));
    for(const key of [sales,today]){
      assert.equal(client.getQueryData(key(identity)),undefined);
      assert.equal(client.getQueryData(key(scopes[3])),'cached');
    }
  } finally {client.clear();}
});

test('cache eviction failure cannot publish verified success or reopen the attempt',async()=>{
  const f=fixture(),run=createSourceOnlySalesReviewAttempt();
  const {client}=cachedReview(f);
  client.removeQueries=()=>{throw new Error('cache unavailable');};
  try {
    assert.deepEqual(await run(seed(),signal(),f.ports),state('unconfirmed'));
    assert.deepEqual(await run(seed(),signal(),f.ports),state('held'));
    assert.equal(f.seen.filter(x=>x==='submit').length,1);
  } finally {client.clear();}
});
