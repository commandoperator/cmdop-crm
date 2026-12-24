import assert from 'node:assert/strict';
import test from 'node:test';
import { QueryClient } from '@tanstack/react-query';
import { salesListKey } from '../../app/_lib/gateway/sales-query-cache.mjs';
import { todayQueryKey } from '../../app/_lib/gateway/today-query-cache.mjs';
import { directoryListKey } from '../../app/_lib/gateway/directory-query-cache.mjs';
import { purgeAfterPotentialSalesChange } from '../../app/_lib/gateway/sales-cache-reconciliation.mjs';

const tenantId='11111111-1111-4111-8111-111111111111';
const projectId='22222222-2222-4222-8222-222222222222';
const principalId='33333333-3333-4333-8333-333333333333';
const recordId='44444444-4444-4444-8444-444444444444';
const revisionA='a'.repeat(64),revisionB='b'.repeat(64);
const scope={tenantId,projectId,principalId,sessionVersion:7};
const cmd=(resultState='verified')=>({operationId:'crm_sales_deal_stage',
  recordId,expectedVersion:6,resultState});
const query=()=>new QueryClient({defaultOptions:{queries:{retry:false}}});
const salesKey=s=>salesListKey(s,'board',undefined,revisionA);
const todayKey=s=>todayQueryKey(s,revisionA);
const directoryKey=s=>directoryListKey(s,'contact','');
function seed(client){
  const otherProject={...scope,projectId:'55555555-5555-4555-8555-555555555555'};
  const otherActor={...scope,principalId:'66666666-6666-4666-8666-666666666666'};
  const newEpoch={...scope,sessionVersion:8};
  for(const s of [scope,otherProject,otherActor,newEpoch]){
    client.setQueryData(salesKey(s),{payload:`Sales-${s.projectId}-${s.principalId}-${s.sessionVersion}`});
    client.setQueryData(todayKey(s),{payload:`Today-${s.projectId}-${s.principalId}-${s.sessionVersion}`});
    client.setQueryData(directoryKey(s),{payload:`Directory-${s.projectId}-${s.principalId}-${s.sessionVersion}`});
  }
  client.setQueryData(salesListKey(scope,'leads','all',revisionB),{payload:'changed revision cache'});
  client.setQueryData(todayQueryKey(scope,revisionB),{payload:'changed revision today'});
  return {otherProject,otherActor,newEpoch};
}

test('actual server-verified write discards matching Sales + Today every revision, but not People or another scope/epoch',async()=>{
  const client=query();const others=seed(client);
  const value=await purgeAfterPotentialSalesChange(client,scope,cmd('verified'));
  assert.deepEqual(value,{purged:['sales','today'],state:'verified'});
  for(const key of [salesKey(scope),todayKey(scope),
    salesListKey(scope,'leads','all',revisionB),todayQueryKey(scope,revisionB)])
    assert.equal(client.getQueryData(key),undefined);
  assert.ok(client.getQueryData(directoryKey(scope)),'a stage-move never changes an unrelated People directory');
  for(const s of Object.values(others)){
    assert.ok(client.getQueryData(salesKey(s)),JSON.stringify(s));
    assert.ok(client.getQueryData(todayKey(s)),JSON.stringify(s));
    assert.ok(client.getQueryData(directoryKey(s)),JSON.stringify(s));
  }
  client.clear();
});

test('lost HTTP reply may have COMMITTED; unknown/conflict/denied after actual submit must evict stale Sales and Today',async()=>{
  for(const resultState of ['unconfirmed','conflict','denied']){
    const client=query();seed(client);
    assert.deepEqual(await purgeAfterPotentialSalesChange(client,scope,cmd(resultState)),
      {purged:['sales','today'],state:resultState});
    assert.equal(client.getQueryData(salesKey(scope)),undefined);
    assert.equal(client.getQueryData(todayKey(scope)),undefined);
    assert.ok(client.getQueryData(directoryKey(scope)));
    client.clear();
  }
});

test('cache purge cancels pending same-scope results, so an old late network reply cannot resurrect a stale stage',async()=>{
  const client=query();let finish;
  const key=salesKey(scope);
  const pending=client.fetchQuery({queryKey:key,retry:false,queryFn:()=>new Promise(resolve=>{
    finish=()=>resolve({payload:'late verified old value'});
  })});
  assert.equal(typeof finish,'function');
  await purgeAfterPotentialSalesChange(client,scope,cmd());
  finish();await pending.catch(()=>undefined);
  assert.equal(client.getQueryData(key),undefined);
  client.clear();
});

test('no unauthorized synthetic outcome can trigger purge or an implicit network fetch',async()=>{
  const invalid=[
    {operationId:'crm_sales_deal_stage',recordId,expectedVersion:6,resultState:'held'},
    {operationId:'crm_sales_deal_follow_up',recordId,expectedVersion:6,resultState:'verified'},
    {...cmd(),recordId:'../../foreign'},
    {...cmd(),expectedVersion:0},
    {...cmd(),resultState:'pending'},
  ];
  for(const event of invalid){
    const client=query();seed(client);
    await assert.rejects(purgeAfterPotentialSalesChange(client,scope,event),TypeError);
    assert.ok(client.getQueryData(salesKey(scope)));
    assert.ok(client.getQueryData(todayKey(scope)));
    client.clear();
  }
  for(const broken of [
    {...scope,sessionVersion:0},
    {...scope,sessionVersion:'new'},
    {...scope,principalId:'foreign'},
    {...scope,projectId:'not a uuid'},
  ]){
    const client=query();seed(client);
    await assert.rejects(purgeAfterPotentialSalesChange(client,broken,cmd()),TypeError);
    assert.ok(client.getQueryData(salesKey(scope)));
    client.clear();
  }
});

test('reconciliation is one pure QUERYCLIENT operation: no browser storage, direct Django fetch or singleton',()=>{
  const source=requireSource();
  for(const forbidden of [/\bfetch\s*\(/,/new\s+QueryClient\s*\(/,
    /(?:window|document)\.(?:localStorage|sessionStorage|cookie)/,
    /crmSalesDealStage\(/,/submit\(/,/\/api\/apix\/crm/]){
    assert.doesNotMatch(source,forbidden);
  }
});
function requireSource(){
  // Node ESM test imports the source under test above; this source-text guard
  // also prevents a future contributor from smuggling a write into eviction.
  return requireFS(new URL('../../app/_lib/gateway/sales-cache-reconciliation.mjs',import.meta.url),'utf8');
}
import {readFileSync as requireFS} from 'node:fs';
