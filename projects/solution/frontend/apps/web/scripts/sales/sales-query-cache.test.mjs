import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {QueryClient} from '@tanstack/react-query';
import {guardedSalesReadCore} from '../../app/_workspace/sales-read-guard.ts';
import {salesListKey,readSalesListCached,purgeSalesScope,purgeSalesIdentity} from '../../app/_lib/gateway/sales-query-cache.mjs';

const tenantId='11111111-1111-4111-8111-111111111111';
const projectId='22222222-2222-4222-8222-222222222222';
const principalId='33333333-3333-4333-8333-333333333333';
const version=5;
const revisionA='a'.repeat(64),revisionB='b'.repeat(64);
const scope={tenantId,projectId,principalId,sessionVersion:version};
const client=()=>new QueryClient({defaultOptions:{queries:{retry:false}}});
const page=(label='Test')=>({leads:[{id:'44444444-4444-4444-8444-444444444444',name:label}],nextCursor:null});
const board=(label='Buyers')=>({pipeline:label,stages:[],pipelines:[{key:'buyers',name:label}]});
const parseLeads=x=>{
  if(!x||!Array.isArray(x.leads)||x.leads.some(row=>!row?.name)||!(x.nextCursor===null||typeof x.nextCursor==='string'))
    throw Error('Invalid LeadPage');
  return x;
};
const parseBoard=x=>{
  if(!x||!Array.isArray(x.stages)||!Array.isArray(x.pipelines)||typeof x.pipeline!=='string')
    throw Error('Invalid Board');
  return x;
};
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));

const options={staleTime:30_000};

test('one canonical key encodes exact current principal/epoch/tenant/project/permission revision/operation/filter, no bearer',()=>{
  const a=salesListKey(scope,'leads','all',revisionA);
  assert.deepEqual(a.slice(0,3),['crm','sales','web']);
  assert.deepEqual(a,salesListKey({...scope},'leads','all',revisionA));
  for(const [s,kind,status,revision] of [
    [{...scope,tenantId:'other-tenant'},'leads','all',revisionA],
    [{...scope,projectId:'other-project'},'leads','all',revisionA],
    [{...scope,principalId:'other-actor'},'leads','all',revisionA],
    [{...scope,sessionVersion:6},'leads','all',revisionA],
    [scope,'leads','new',revisionA],
    [scope,'board',undefined,revisionA],
    [scope,'leads','all',revisionB],
  ])assert.notDeepEqual(a,salesListKey(s,kind,status,revision));
  assert.ok(!JSON.stringify(a).includes('Bearer'));
  for(const invalid of [null,undefined,'',0,Number.NaN])
    assert.throws(()=>salesListKey({...scope,sessionVersion:invalid},'leads','all',revisionA));
  for(const kind of ['deal','grant','command','reply','all'])
    assert.throws(()=>salesListKey(scope,kind,'all',revisionA));
  for(const filter of ['converted','converted','unknown','../../'])
    assert.throws(()=>salesListKey(scope,'leads',filter,revisionA));
  // One reviewed pipeline key gets its own key; anything else is still a free filter and refused.
  assert.notDeepEqual(salesListKey(scope,'board','rent',revisionA),salesListKey(scope,'board',undefined,revisionA));
  assert.deepEqual(salesListKey(scope,'board','rent',revisionA).at(-1),'rent');
  for(const filter of ['','../../','bad key','-lead','x'.repeat(65),7])
    assert.throws(()=>salesListKey(scope,'board',filter,revisionA),String(filter));
  assert.throws(()=>salesListKey(scope,'leads','all','short'),'receipt revision must be native SHA256');
});

test('two observers and a warm route return reuse one successful server Board GET per permission generation',async()=>{
  const q=client();let network=0,complete;
  const start=()=>{network++;return new Promise(resolve=>{complete=resolve;});};
  const a=readSalesListCached(q,scope,'board',undefined,revisionA,start,parseBoard);
  const b=readSalesListCached(q,scope,'board',undefined,revisionA,start,parseBoard);
  assert.equal(network,1);
  complete(board());
  assert.deepEqual(await a,await b);
  assert.deepEqual(await readSalesListCached(q,scope,'board',undefined,revisionA,
    ()=>{network++;return board('Not expected');},parseBoard),board());
  assert.equal(network,1);
  q.clear();
});

test('bounded first LeadPage is cached by exact filter; next cursor pages are intentionally never in this cache',async()=>{
  const q=client();let reads=0;
  const read=()=>{reads++;return page(String(reads));};
  assert.deepEqual(await readSalesListCached(q,scope,'leads','all',revisionA,read,parseLeads),page('1'));
  assert.deepEqual(await readSalesListCached(q,scope,'leads','all',revisionA,read,parseLeads),page('1'));
  assert.equal(reads,1);
  await readSalesListCached(q,scope,'leads','new',revisionA,read,parseLeads);
  assert.equal(reads,2);
  const captured=q.getQueryData(salesListKey(scope,'leads','all',revisionA));
  assert.deepEqual(captured,page('1'));
  assert.equal(captured.nextCursor,null);
  q.clear();
});

test('explicit retry and elapsed 30ms stale window refetch without background polling or generic retries',async()=>{
  const q=client();let reads=0;
  const read=()=>{reads++;return board(String(reads));};
  await readSalesListCached(q,scope,'board',undefined,revisionA,read,parseBoard,{staleTime:30});
  await readSalesListCached(q,scope,'board',undefined,revisionA,read,parseBoard,{staleTime:30});
  assert.equal(reads,1);
  await delay(42);
  assert.equal((await readSalesListCached(q,scope,'board',undefined,revisionA,read,parseBoard,{staleTime:30})).pipeline,'2');
  await readSalesListCached(q,scope,'board',undefined,revisionA,read,parseBoard,{refresh:true});
  assert.equal(reads,3);q.clear();
});

test('invalid success body or parser throws: never cache cross-kind/private partial payload',async()=>{
  const q=client(),key=salesListKey(scope,'leads','all',revisionA);
  await assert.rejects(readSalesListCached(q,scope,'leads','all',revisionA,
    ()=>({leads:[{other:'unreviewed'}],nextCursor:null}),parseLeads));
  assert.equal(q.getQueryData(key),undefined);
  await assert.rejects(readSalesListCached(q,scope,'leads','all',revisionA,
    ()=>page('Good'),()=>{throw Error('generated Zod parser refused');}));
  assert.equal(q.getQueryData(key),undefined);
  await readSalesListCached(q,scope,'leads','all',revisionA,()=>page(),parseLeads);
  assert.deepEqual(q.getQueryData(key),page());q.clear();
});

test('a new native 64-char workspace access revision atomically retires old revision entries and ignores late results',async()=>{
  const q=client(),old=salesListKey(scope,'board',undefined,revisionA);
  let done;
  const pending=readSalesListCached(q,scope,'board',undefined,revisionA,
    ()=>new Promise(resolve=>{done=()=>resolve(board('OLD'))}),parseBoard);
  assert.equal(typeof done,'function');
  assert.deepEqual(await readSalesListCached(q,scope,'board',undefined,revisionB,
    ()=>board('CURRENT'),parseBoard),board('CURRENT'));
  done();await pending.catch(()=>undefined);
  assert.equal(q.getQueryData(old),undefined);
  assert.deepEqual(q.getQueryData(salesListKey(scope,'board',undefined,revisionB)),board('CURRENT'));
  q.clear();
});

test('scope/project denial and logout remove only matching identity/scope and cancel late async read',async()=>{
  const q=client();const other={...scope,projectId:'other-project'};
  await readSalesListCached(q,scope,'board',undefined,revisionA,()=>board('SECRET'),parseBoard);
  await readSalesListCached(q,other,'board',undefined,revisionA,()=>board('OTHER'),parseBoard);
  await purgeSalesScope(q,scope);
  assert.equal(q.getQueryData(salesListKey(scope,'board',undefined,revisionA)),undefined);
  assert.deepEqual(q.getQueryData(salesListKey(other,'board',undefined,revisionA)),board('OTHER'));
  const newEpoch={...scope,sessionVersion:6};
  await readSalesListCached(q,newEpoch,'board',undefined,revisionA,()=>board('NEW'),parseBoard);
  await purgeSalesIdentity(q,{principalId,sessionVersion:5});
  assert.equal(q.getQueryData(salesListKey(other,'board',undefined,revisionA)),undefined);
  assert.deepEqual(q.getQueryData(salesListKey(newEpoch,'board',undefined,revisionA)),board('NEW'));
  q.clear();
});

test('fresh Django workspace+Sales grant on warm hit is required even if cached Board still looks ready',async()=>{
  const q=client();let network=0;const calls=[];let permit=true;let revision=revisionA;
  const deps={
    receipt:async()=>{calls.push('receipt');return {
      tenantId,projectId,viewerId:principalId,accessRevision:revision,
    };},
    sales:async()=>{calls.push('sales');return {read:permit,change:false,final:false};},
  };
  const guarded=()=>guardedSalesReadCore(scope,new AbortController().signal,async(_options,{accessRevision})=>{
    calls.push('current-access-revision');
    assert.equal(accessRevision,revision,'cache generation belongs to actual fresh guard receipt');
    return readSalesListCached(q,scope,'board',undefined,accessRevision,
      ()=>{network++;calls.push('board-network');return board();},parseBoard);
  },deps);
  await guarded();await guarded();
  assert.deepEqual(calls.slice(0,5),['receipt','sales','current-access-revision','board-network','sales']);
  assert.deepEqual(calls.slice(5,10),['receipt','receipt','sales','current-access-revision','sales']);
  assert.equal(network,1);
  permit=false;
  await assert.rejects(guarded(),/Sales read not permitted/);
  assert.equal(network,1,'current refusal cannot read or publish even a warm Board');
  // The actual host catch then retires this entire project collection.
  await purgeSalesScope(q,scope);
  assert.equal(q.getQueryData(salesListKey(scope,'board',undefined,revisionA)),undefined);
  permit=true;revision=revisionB;
  await guarded();
  assert.equal(network,2,'the newly granted access revision gets a new Board');
  q.clear();
});

test('each SSR Request has an independent QueryClient, no module singleton and no durable browser storage',async()=>{
  const q=client(),other=client();let n=0;
  const read=()=>{n++;return board(String(n));};
  await readSalesListCached(q,scope,'board',undefined,revisionA,read,parseBoard);
  await readSalesListCached(other,scope,'board',undefined,revisionA,read,parseBoard);
  assert.equal(n,2);q.clear();other.clear();
  const text=readFileSync(new URL('../../app/_lib/gateway/sales-query-cache.mjs',import.meta.url),'utf8');
  assert.doesNotMatch(text,/new\s+QueryClient\s*\(/);
  assert.doesNotMatch(text,/(?:window|document)\.(?:localStorage|sessionStorage|cookie)|access_token/i);
});

test('actual signed-in sales page checks current Sales+workspace grants BEFORE accessing any warm Board/Lead cache',()=>{
  const text=readFileSync(new URL('../../app/_workspace/sales.tsx',import.meta.url),'utf8');
  const frame=readFileSync(new URL('../../app/_workspace/frame.tsx',import.meta.url),'utf8');
  assert.match(text,/useQueryClient\(\)/);
  assert.match(text,/guardedSalesRead\(/);
  assert.match(text,/accessRevision/);
  assert.doesNotMatch(text,/crmWorkspaceInboxAccess\(/,'native workspace receipt is already fetched by guard, no fifth GET');
  assert.match(text,/readSalesListCached\(/);
  assert.match(text,/purgeSalesScope\(/);
  assert.match(text,/salesScopeRefused\(error\)/);
  assert.match(text,/if \(salesScopeRefused\(error\)\) \{ setSelectedId\(null\); setList\(\{ state: 'denied' \}\); \}/);
  assert.match(text,/sessionVersion/);
  assert.doesNotMatch(text,/localStorage|sessionStorage|new QueryClient/);
  assert.match(frame,/purgeSalesIdentity\(/);
  assert.match(frame,/sessionVersion/);
  assert.match(frame,/<BaseApp\b/);
  // The selected Deal/Lead detail and the second cursor page must remain
  // uncached and guarded with fresh no-store Django options.
  assert.match(text,/crmReviewedSalesDeal\(/);
  assert.match(text,/crmReviewedSalesLead\(/);
  assert.match(text,/after: cursor/);
});
