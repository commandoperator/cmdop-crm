import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { createSourceOnlySalesCommandFence } from '../../app/_lib/gateway/sales-command-fence.mjs';

const tenantId='11111111-1111-4111-8111-111111111111';
const projectId='22222222-2222-4222-8222-222222222222';
const leadId='33333333-3333-4333-8333-333333333333';
const dealId='44444444-4444-4444-8444-444444444444';
const commandId='55555555-5555-4555-8555-555555555555';
const contactId='66666666-6666-4666-8666-666666666666';
const scope=Object.freeze({tenantId,projectId,principalId:'staff-id'});
const currentReceipt=()=>({tenantId,projectId,viewerId:'staff-id',accessRevision:'r'.repeat(64)});
const changeGrant=()=>({read:true,change:true,final:false});
const bodies={
  crm_sales_lead_status:{commandId,expectedVersion:7,status:'qualified'},
  crm_sales_lead_convert:{commandId,expectedVersion:7,contactId,pipeline:'buyers',evidence:'Current human-scoped evidence'},
  crm_sales_deal_stage:{commandId,expectedVersion:7,stage:'working',evidence:'Human entered evidence'},
  crm_sales_deal_stage_undo:{commandId,expectedVersion:7,evidence:'Reviewed undo evidence',confirmFinal:false},
  crm_sales_deal_follow_up:{commandId,expectedVersion:7,on:'2026-12-15'},
};
const input=(operationId='crm_sales_lead_status')=>({
  scope:{...scope},operationId,
  target:operationId.startsWith('crm_sales_lead_')
    ? {entity:'lead',id:leadId,version:7}
    : {entity:'deal',id:dealId,version:7,...(operationId==='crm_sales_deal_stage_undo'?{changeId:17}:{})},
  body:{...bodies[operationId]},
});
const calls=()=> {
  const seen=[];
  let resultingVersion=7;
  const deps={
    receipt:async(s,o)=>{seen.push('receipt');assert.equal(s.projectId,projectId);assert.equal(o.cache,'no-store');assert.equal(o.validation,'strict');return currentReceipt();},
    sales:async(s,o)=>{seen.push('sales');assert.equal(s.tenantId,tenantId);assert.equal(o.expectedStatus,200);return changeGrant();},
    record:async(s,t,o)=>{seen.push('record');assert.equal(o.cache,'no-store');return {id:t.id,version:resultingVersion};},
    submit:async(command,o)=>{
      seen.push('submit');
      assert.equal(o.cache,'no-store');
      assert.equal(command.operationId,input(command.operationId).operationId);
      assert.equal(Object.isFrozen(command.body),true);
      assert.equal(Object.isFrozen(command.scope),true);
      assert.equal(command.scope.principalId,scope.principalId);
      assert.equal('sendEmail' in command.body,false);
      resultingVersion++;
      return {status:200,body:{id:command.target.id,version:resultingVersion}};
    },
  };
  return {seen,deps,setResultVersion:v=>{resultingVersion=v;}};
};
const result=state=>({state});
const signal=()=>new AbortController().signal;

test('five reviewed source-only commands run exactly once with current double-fence and readback; no UI/proxy integration',async()=>{
  for(const op of Object.keys(bodies)){
    const {seen,deps}=calls();
    const value=await createSourceOnlySalesCommandFence()(input(op),signal(),deps);
    assert.deepEqual(value,result('verified'),op);
    assert.deepEqual(seen,['receipt','sales','record','receipt','sales','submit','receipt','sales','record'],op);
  }
  const route=readFileSync(new URL('../../app/api/apix/crm/[...path]/route.ts',import.meta.url),'utf8');
  assert.match(route,/export async function POST\(request: Request\)/);
  assert.match(route,/export async function PUT\(request: Request\)/);
  assert.match(route,/return writeCommand\(request, 'POST'\)/);
  assert.match(route,/return writeCommand\(request, 'PUT'\)/);
  assert.match(route,/CRM_WEB_STAGE === 'integration'/);
  assert.match(route,/CRM_WEB_SALES_MUTATIONS === 'enabled'/);
  assert.doesNotMatch(route,/sales-command-fence|projectSalesWriteBody/);
  const browser=readFileSync(new URL('../../app/_lib/gateway/browser-reads.ts',import.meta.url),'utf8');
  assert.doesNotMatch(browser,/crmReviewedSalesStatus|crmReviewedSalesConvert|crmReviewedSalesMove|crmReviewedSalesUndo|crmReviewedSalesFollowUp/);
});

test('invalid operation, scope, target, body, forged final-stage flag and mismatched revision never touch transport',async()=>{
  const invalid=[];
  const x=input();x.operationId='crm_sales_board';invalid.push(x);
  const y=input();y.scope.tenantId='someone-else';invalid.push(y);
  const z=input();z.target.id='not-a-uuid';invalid.push(z);
  const w=input();w.target.version=8;invalid.push(w);
  const q=input();q.target.entity='deal';invalid.push(q);
  const u=input('crm_sales_deal_stage_undo');u.target.changeId=0;invalid.push(u);
  const v=input('crm_sales_deal_stage');v.target.changeId=10;invalid.push(v);
  const e=input('crm_sales_deal_stage');e.body.confirmFinal=true;invalid.push(e);
  const f=input();f.body.status='converted';invalid.push(f);
  const g=input();g.body.extra='unreviewed';invalid.push(g);
  const h=input();h.scope.externalTenant='cross-project';invalid.push(h);
  for(const item of invalid){
    const {seen,deps}=calls();
    assert.deepEqual(await createSourceOnlySalesCommandFence()(item,signal(),deps),result('held'));
    assert.deepEqual(seen,[]);
  }
});

test('foreign actor, project, tenant and blank current access revision are all withheld before Sales read',async()=>{
  for(const [key,value] of [['tenantId','another'],['projectId','another'],['viewerId','other-staff'],['accessRevision','']]){
    const {seen,deps}=calls();
    deps.receipt=async()=>{seen.push('receipt');return {...currentReceipt(),[key]:value};};
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('held'));
    assert.deepEqual(seen,['receipt']);
  }
});

test('no sales_change/read or revoked grant before submit; no synthetic mutation',async()=>{
  for(const grant of [
    {read:true,change:false,final:false},
    {read:false,change:true,final:false},
    {read:true,change:true,final:'yes'},
  ]){
    const {seen,deps}=calls();
    deps.sales=async()=>{seen.push('sales');return grant;};
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('held'));
    assert.deepEqual(seen,['receipt','sales']);
  }
  for(const key of ['change','final']){
    const {seen,deps}=calls();let n=0;
    deps.sales=async()=>{seen.push('sales');return {...changeGrant(),[key]: n++===0?changeGrant()[key]:!changeGrant()[key]};};
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('held'));
    assert.equal(seen.includes('submit'),false);
  }
});

test('stale current record is conflict without sending, and a changed viewer revokes pre-send',async()=>{
  {
    const {seen,deps}=calls();deps.record=async()=>{seen.push('record');return {id:leadId,version:8};};
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('conflict'));
    assert.deepEqual(seen,['receipt','sales','record']);
  }
  for(const key of ['viewerId','accessRevision']){
    const {seen,deps}=calls();let i=0;
    deps.receipt=async()=>{seen.push('receipt');return i++===0?currentReceipt():{
      ...currentReceipt(),[key]:key==='viewerId'?'another':'different'
    };};
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('held'));
    assert.equal(seen.includes('submit'),false);
  }
});

test('all server 409, 401, 403, 503 and malformed 200 outcomes are conservative, never automatically retried',async()=>{
  for(const [code,expected] of [[409,'conflict'],[401,'denied'],[403,'denied'],[503,'unconfirmed']]){
    const {seen,deps}=calls();
    deps.submit=async()=>{seen.push('submit');return {status:code,body:{detail:'synthetic'}};};
    const run=createSourceOnlySalesCommandFence(),action=input();
    assert.deepEqual(await run(action,signal(),deps),result(expected));
    assert.deepEqual(await run(action,signal(),deps),result('held'));
    assert.equal(seen.filter(x=>x==='submit').length,1,code);
  }
  for(const response of [null,{status:200,body:{id:leadId,version:7}},
    {status:200,body:{id:dealId,version:8}},{status:200,body:{id:leadId,version:9}}]){
    const {deps}=calls();
    deps.submit=async()=>response;
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('unconfirmed'));
  }
});

test('lost response or aborted request may already have committed: do not mint or retry any command',async()=>{
  {
    const {seen,deps}=calls();deps.submit=async()=>{seen.push('submit');throw new Error('connection closed after commit');};
    const run=createSourceOnlySalesCommandFence();
    assert.deepEqual(await run(input(),signal(),deps),result('unconfirmed'));
    assert.deepEqual(await run(input(),signal(),deps),result('held'));
    assert.equal(seen.filter(x=>x==='submit').length,1);
  }
  {
    const {seen,deps}=calls();const controller=new AbortController();
    deps.submit=async()=>{seen.push('submit');controller.abort();return {status:200,body:{id:leadId,version:8}};};
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),controller.signal,deps),result('unconfirmed'));
    assert.equal(seen.filter(x=>x==='submit').length,1);
  }
  {
    const {seen,deps}=calls();const controller=new AbortController();controller.abort();
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),controller.signal,deps),result('held'));
    assert.deepEqual(seen,[]);
  }
});

test('second click during awaited preflight cannot race into two submissions',async()=>{
  const {deps,seen}=calls();const run=createSourceOnlySalesCommandFence();
  let unblock;const gate=new Promise(resolve=>{unblock=resolve;});
  const original=deps.receipt;let first=true;
  deps.receipt=async(...args)=>{if(first){first=false;await gate;}return original(...args);};
  const action=input();
  const pending=run(action,signal(),deps);
  assert.deepEqual(await run(action,signal(),deps),result('held'));
  unblock();
  assert.deepEqual(await pending,result('verified'));
  assert.equal(seen.filter(x=>x==='submit').length,1);
});

test('post-submit grant, actor or version drift never publishes success, even after 200',async()=>{
  for(const variation of ['grant','receipt','record']){
    const {seen,deps}=calls();
    if(variation==='grant'){
      let count=0;
      deps.sales=async()=>{seen.push('sales');return {...changeGrant(),change:++count===3?false:true};};
    }
    if(variation==='receipt'){
      let count=0;
      deps.receipt=async()=>{seen.push('receipt');return {...currentReceipt(),accessRevision:++count===3?'changed':'r'.repeat(64)};};
    }
    if(variation==='record'){
      let count=0;
      deps.record=async(s,t)=>{seen.push('record');return {id:t.id,version:++count===1?7:99};};
    }
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('unconfirmed'));
    assert.equal(seen.filter(x=>x==='submit').length,1);
  }
});

test('submitted scope, target and body stay on the reviewed snapshot despite mutable UI state during preflight',async()=>{
  const {deps,seen}=calls(), run=createSourceOnlySalesCommandFence(), action=input();
  let unblock; const gate=new Promise(resolve=>{unblock=resolve;});
  const original=deps.receipt;let first=true;
  deps.receipt=async(...args)=>{if(first){first=false;await gate;}return original(...args);};
  let observed;
  deps.submit=async command=>{
    seen.push('submit');observed=command;
    return {status:200,body:{id:leadId,version:8}};
  };
  const pending=run(action,signal(),deps);
  action.target.id=dealId;
  action.target.version=8;
  action.scope.tenantId='other-tenant';
  action.body.status='spam';
  action.body.commandId='99999999-9999-4999-8999-999999999999';
  unblock();
  assert.deepEqual(await pending,result('unconfirmed'));
  // Revalidation uses immutable, originally selected actor and record,
  // not mutable values from the click handler after its asynchronous pause.
  assert.equal(observed.target.id,leadId);
  assert.equal(observed.target.version,7);
  assert.equal(observed.scope.tenantId,tenantId);
  assert.equal(observed.body.status,'qualified');
  assert.equal(observed.body.commandId,commandId);
  assert.equal(Object.isFrozen(observed.target),true);
  assert.equal(seen.filter(x=>x==='submit').length,1);
});

test('no injected callback, malformed signal or all-preflight failures never become a backdoor',async()=>{
  const {deps,seen}=calls();
  for(const invalidDeps of [undefined,{}, {...deps,submit:undefined}]){
    assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),invalidDeps),result('held'));
  }
  assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),null,deps),result('held'));
  deps.receipt=async()=>{throw new Error('fixture grant lookup offline');};
  assert.deepEqual(await createSourceOnlySalesCommandFence()(input(),signal(),deps),result('held'));
  assert.deepEqual(seen,[]);
});
