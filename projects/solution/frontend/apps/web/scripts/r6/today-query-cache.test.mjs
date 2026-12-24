import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { QueryClient } from '@tanstack/react-query';
import { todayQueryKey, readTodayCached, purgeTodayScope, purgeTodayIdentity } from '../../app/_lib/gateway/today-query-cache.mjs';

const scope={tenantId:'11111111-1111-4111-8111-111111111111',projectId:'22222222-2222-4222-8222-222222222222',principalId:'33333333-3333-4333-8333-333333333333',sessionVersion:4};
const revA='a'.repeat(64),revB='b'.repeat(64);
const qclient=()=>new QueryClient({defaultOptions:{queries:{retry:false}}});
const data=(day='2026-12-11')=>({today:day,sources:[{id:'mail',kinds:['reply'],coverage:'incomplete',truncated:false}],items:[]});
const parse=page=>{
  if(!page||typeof page.today!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(page.today)||!Array.isArray(page.sources)||!Array.isArray(page.items))throw Error('invalid native Obligations');
  return page;
};
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));

test('only canonical current principal/session/tenant/project/digest, no credentials or UI filter, shares server facts between two profiles',()=>{
  const base=todayQueryKey(scope,revA);
  assert.deepEqual(base.slice(0,3),['crm','today','web']);
  assert.deepEqual(base,todayQueryKey({...scope},revA));
  for(const [s,r] of [[{...scope,tenantId:'other'},revA],[{...scope,projectId:'other'},revA],[{...scope,principalId:'other'},revA],[{...scope,sessionVersion:5},revA],[scope,revB]])assert.notDeepEqual(base,todayQueryKey(s,r));
  for(const value of [null,undefined,0,NaN])assert.throws(()=>todayQueryKey({...scope,sessionVersion:value},revA));
  for(const value of ['short','A'.repeat(64),'unknown'])assert.throws(()=>todayQueryKey(scope,value));
  assert.ok(!JSON.stringify(base).includes('Bearer'));
});

test('current native Today first-page read is deduplicated and reused during warm navigation with no guessed day',async()=>{
  const q=qclient();let reads=0,finish;
  const load=()=>{reads++;return new Promise(resolve=>{finish=resolve;});};
  const a=readTodayCached(q,scope,revA,load,parse);
  const b=readTodayCached(q,scope,revA,load,parse);
  assert.equal(reads,1);
  finish(data('2026-12-11'));
  assert.deepEqual(await a,await b);
  assert.deepEqual(await readTodayCached(q,scope,revA,()=>{reads++;return data('2026-12-12')},parse),data('2026-12-11'));
  assert.equal(reads,1);
  q.clear();
});

test('native server day, incomplete source counts and missing due remain exact in warmed data',async()=>{
  const q=qclient();const a=data('2026-12-12');
  a.sources.push({id:'deals',kinds:['followup'],coverage:'unavailable',truncated:true});
  a.items.push({id:'i',kind:'reply',sourceId:'mail',contactId:null,contactName:null,dealId:null,dealName:null,dueOn:null,revision:'r'});
  assert.deepEqual(await readTodayCached(q,scope,revA,()=>a,parse),a);
  assert.deepEqual(await readTodayCached(q,scope,revA,()=>data('2026-12-15'),parse),a);
  assert.equal(q.getQueryData(todayQueryKey(scope,revA)).today,'2026-12-12');
  q.clear();
});

test('retry, focus and bounded freshness request a new native read, not background polling',async()=>{
  const q=qclient();let calls=0;
  const read=()=>{calls++;return data('2026-12-'+String(10+calls));};
  await readTodayCached(q,scope,revA,read,parse,{staleTime:30});
  await readTodayCached(q,scope,revA,read,parse,{staleTime:30});
  assert.equal(calls,1);
  await wait(39);
  assert.equal((await readTodayCached(q,scope,revA,read,parse,{staleTime:30})).today,'2026-12-12');
  await readTodayCached(q,scope,revA,read,parse,{refresh:true});
  assert.equal(calls,3);q.clear();
});

test('invalid successful native response never gets cached or overstates unavailable facts',async()=>{
  const q=qclient();const key=todayQueryKey(scope,revA);
  await assert.rejects(readTodayCached(q,scope,revA,()=>({today:'2026-12-10',items:[]}),parse));
  assert.equal(q.getQueryData(key),undefined);
  await assert.rejects(readTodayCached(q,scope,revA,()=>data(),()=>{throw Error('actual generated Zod refused')}));
  assert.equal(q.getQueryData(key),undefined);
  q.clear();
});

test('a new native access revision cancels and removes previous pending state, late result cannot reappear',async()=>{
  const q=qclient();let finish;
  const old=readTodayCached(q,scope,revA,()=>new Promise(resolve=>{finish=()=>resolve(data('2026-12-10'))}),parse);
  assert.equal(typeof finish,'function');
  assert.deepEqual(await readTodayCached(q,scope,revB,()=>data('2026-12-11'),parse),data('2026-12-11'));
  finish();await old.catch(()=>undefined);
  assert.equal(q.getQueryData(todayQueryKey(scope,revA)),undefined);
  assert.equal(q.getQueryData(todayQueryKey(scope,revB)).today,'2026-12-11');
  q.clear();
});

test('a denied project is purged without deleting another authorized project, logout removes only previous identity epoch',async()=>{
  const q=qclient(),other={...scope,projectId:'different'};
  await readTodayCached(q,scope,revA,()=>data('2026-12-10'),parse);
  await readTodayCached(q,other,revA,()=>data('2026-12-11'),parse);
  await purgeTodayScope(q,scope);
  assert.equal(q.getQueryData(todayQueryKey(scope,revA)),undefined);
  assert.equal(q.getQueryData(todayQueryKey(other,revA)).today,'2026-12-11');
  const current={...scope,sessionVersion:5};
  await readTodayCached(q,current,revA,()=>data('2026-12-12'),parse);
  await purgeTodayIdentity(q,{principalId:scope.principalId,sessionVersion:4});
  assert.equal(q.getQueryData(todayQueryKey(other,revA)),undefined);
  assert.equal(q.getQueryData(todayQueryKey(current,revA)).today,'2026-12-12');
  q.clear();
});

test('independent SSR QueryClient means no cross-request private data and no browser persistence',async()=>{
  const a=qclient(),b=qclient();let n=0;
  const read=()=>{n++;return data('2026-12-'+String(10+n));};
  await readTodayCached(a,scope,revA,read,parse);
  await readTodayCached(b,scope,revA,read,parse);
  assert.equal(n,2);a.clear();b.clear();
  const source=readFileSync(new URL('../../app/_lib/gateway/today-query-cache.mjs',import.meta.url),'utf8');
  assert.doesNotMatch(source,/new\s+QueryClient\s*\(/);
  assert.doesNotMatch(source,/(?:window|document)\.(?:localStorage|sessionStorage|cookie)|access_token/i);
});

test('actual Today host calls fresh two native Django receipts before and after cached Obligations; exact Deal still uncached',()=>{
  const source=readFileSync(new URL('../../app/_workspace/today.tsx',import.meta.url),'utf8');
  const frame=readFileSync(new URL('../../app/_workspace/frame.tsx',import.meta.url),'utf8');
  assert.match(source,/useQueryClient\(\)/);
  assert.match(source,/readTodayCached\(/);
  assert.match(source,/crmWorkspaceInboxAccess\(/);
  assert.match(source,/before\.accessRevision !== after\.accessRevision/);
  assert.match(source,/purgeTodayScope\(/);
  assert.match(source,/sessionVersion/);
  assert.match(source,/crmReviewedSalesDeal\(/);
  assert.match(source,/currentTodayDeal\(/);
  assert.doesNotMatch(source,/Date\.(?:now|parse)|new Date\(|localStorage|sessionStorage/);
  assert.match(frame,/purgeTodayIdentity\(/);
  assert.match(frame,/<BaseApp\b/);
});
