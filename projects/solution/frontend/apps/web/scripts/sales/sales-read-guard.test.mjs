import assert from 'node:assert/strict';
import test from 'node:test';
import { guardedSalesReadCore, readOnlySalesGrant, salesReadOptions } from '../../app/_workspace/sales-read-guard.ts';

const scope={tenantId:'11111111-1111-4111-8111-111111111111',
  projectId:'22222222-2222-4222-8222-222222222222',principalId:'7'};
const receipt=()=>({tenantId:scope.tenantId,projectId:scope.projectId,
  viewerId:scope.principalId,accessRevision:'a'.repeat(64)});
const grant=()=>({read:true,change:false,final:false});
const shared=()=>{
  const calls=[];
  return {calls,deps:{receipt:async (t,p,options)=>{
    assert.equal(t,scope.tenantId);assert.equal(p,scope.projectId);
    assert.equal(options.cache,'no-store');calls.push('receipt');return receipt();
  },sales:async(t,p,options)=>{
    assert.equal(t,scope.tenantId);assert.equal(p,scope.projectId);
    assert.equal(options.validation,'strict');calls.push('sales');return grant();
  }}};
};

test('valid current actor+project sees one bounded read, with grants checked before and after',async()=>{
  const {deps,calls}=shared();
  const signal=new AbortController().signal;
  const rows={leads:[{id:'synthetic'}]};
  const answer=await guardedSalesReadCore(scope,signal,async options=>{
    assert.equal(options.signal,signal);calls.push('read');return rows;
  },deps);
  assert.equal(answer,rows);
  assert.deepEqual(calls,['receipt','sales','read','sales','receipt']);
  assert.deepEqual(salesReadOptions(signal),{signal,cache:'no-store',expectedStatus:200,validation:'strict'});
  assert.deepEqual(readOnlySalesGrant,{read:true,change:false,final:false});
});

test('the FIRST already authorized workspace receipt revision is passed to the one guarded read without a third GET',async()=>{
  const {deps,calls}=shared();
  const observed=await guardedSalesReadCore(scope,new AbortController().signal,
    async (options,context)=>{
      calls.push('read');
      assert.equal(options.cache,'no-store');
      assert.deepEqual(context,{accessRevision:'a'.repeat(64)});
      return {privateRows:[1]};
    },deps);
  assert.deepEqual(observed,{privateRows:[1]});
  assert.deepEqual(calls,['receipt','sales','read','sales','receipt']);
  assert.equal(calls.filter(x=>x==='receipt').length,2,'no additional pre-list receipt fetch');
});

test('foreign actor, tenant or project cannot reach the Sales read',async()=>{
  for(const key of ['viewerId','tenantId','projectId','accessRevision']){
    const {deps,calls}=shared();
    deps.receipt=async()=>{
      calls.push('receipt');return {...receipt(),[key]:key==='accessRevision'?'':'wrong'};
    };
    await assert.rejects(guardedSalesReadCore(scope,new AbortController().signal,
      async()=>{assert.fail('not allowed to read');},deps),/viewer or workspace changed/);
    assert.deepEqual(calls,['receipt']);
  }
});

test('revoked Sales grant before a read denies the fetch',async()=>{
  const {deps,calls}=shared();
  deps.sales=async()=>{calls.push('sales');return {read:false,change:false,final:false};};
  await assert.rejects(guardedSalesReadCore(scope,new AbortController().signal,
    async()=>assert.fail('must not read'),deps),/Sales read not permitted/);
  assert.deepEqual(calls,['receipt','sales']);
});

test('revoked grant after a successful backend read does not return stale private rows',async()=>{
  const {deps,calls}=shared();let count=0;
  deps.sales=async()=>{calls.push('sales');return {...grant(),read:++count===1};};
  await assert.rejects(guardedSalesReadCore(scope,new AbortController().signal,
    async()=>{calls.push('read');return {privateRows:[1]};},deps),/Sales grant changed/);
  assert.deepEqual(calls,['receipt','sales','read','sales']);
});

test('Sales change/final grant changes deny publish even though the UI has no commands',async()=>{
  for(const key of ['change','final']){
    const {deps}=shared();let count=0;
    deps.sales=async()=>({...grant(),[key]:++count>1});
    await assert.rejects(guardedSalesReadCore(scope,new AbortController().signal,
      async()=>({privateRows:[1]}),deps),/Sales grant changed/);
  }
});

test('changed workspace access revision or actor after read never publishes old data',async()=>{
  for(const key of ['accessRevision','viewerId']){
    const {deps}=shared();let count=0;
    deps.receipt=async()=>({...receipt(),[key]:++count===1?receipt()[key]:key==='viewerId'?'8':'b'.repeat(64)});
    await assert.rejects(guardedSalesReadCore(scope,new AbortController().signal,
      async()=>({privateRows:[1]}),deps),/changed/);
  }
});

test('abort before and during read interrupts before any private data is published',async()=>{
  const {deps,calls}=shared();const already=new AbortController();already.abort();
  await assert.rejects(guardedSalesReadCore(scope,already.signal,async()=>assert.fail('read'),deps),/aborted/);
  assert.deepEqual(calls,[]);
  const active=new AbortController();
  await assert.rejects(guardedSalesReadCore(scope,active.signal,
    async()=>{active.abort();return {privateRows:[1]};},deps),/aborted/);
});

test('Django 403/401 errors pass through as errors, not an empty known-zero result',async()=>{
  for(const code of [401,403]){
    const {deps}=shared();
    const denied=Object.assign(new Error('Denied'),{name:'APIError',statusCode:code});
    deps.sales=async()=>{throw denied;};
    await assert.rejects(guardedSalesReadCore(scope,new AbortController().signal,
      async()=>({leads:[]}),deps),e=>e===denied);
  }
});

test('the page asks Sales, not the mailbox, who reads: a project without mail has leads too',async()=>{
  const source=await (await import('node:fs/promises')).readFile(new URL('../../app/_workspace/sales-session.ts',import.meta.url),'utf8');
  assert.match(source,/receipt: crmReviewedSalesAccess,\n  sales: crmReviewedSalesAccess,/);
  assert.doesNotMatch(source,/crmWorkspaceInboxAccess/);
});
