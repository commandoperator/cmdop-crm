import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { projectRealtyRead, createRealtyReadBoundary, REALTY_READ_LIMITS } from '../../app/_lib/gateway/realty-read-projection.mjs';

// Synthetic data, shaped as consumers/realty/api.py answers.
const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const deal='44444444-4444-4444-8444-444444444444';
const other='66666666-6666-4666-8666-666666666666';
const contact='55555555-5555-4555-8555-555555555555';
const base=`https://crm.example.test/api/apix/crm/tenants/${tenant}/projects/${project}/ext/realty/deal-room/`;
const room=()=>({pipelines:[{key:'buyers',name:'Buyers'},{key:'sellers',name:'Sellers'}],pipeline:null,
  rows:[{id:deal,name:'Example villa',people:['Test buyer'],pipelineKey:'buyers',pipeline:'Buyers',stage:'Offer',
    likelihood:{percent:60,source:'probability'},nextFollowUpOn:'2026-12-18',closingOn:null,overdue:false},
   {id:other,name:'Example flat',people:[],pipelineKey:'sellers',pipeline:'Sellers',stage:'Listing',
    likelihood:null,nextFollowUpOn:null,closingOn:'2027-01-12',overdue:true}],
  band:[{key:'buyers',label:'Buyers',count:1},{key:'sellers',label:'Sellers',count:1}],total:2,truncated:false});
const opportunity=()=>({id:deal,name:'Example villa',pipeline:'Buyers',
  path:[{key:'new',name:'New'},{key:'offer',name:'Offer'}],current:'offer',outcome:'open',
  likelihood:{percent:60,source:'probability'},likelihoodReason:'Second viewing',budgetBand:'1M-2M',area:'Example bay',
  product:['villa'],milestones:[{key:'follow-up',label:'Next follow-up',on:'2026-12-18',state:'next'}],
  people:[{contactId:contact,name:'Test buyer',role:'client',others:[{id:other,name:'Example flat',stage:'Listing'}]}],
  nextStep:'Send the offer draft',evidence:'Synthetic\nnote',
  timeline:[{id:1,fromStage:null,toStage:'New',evidence:'Synthetic record',at:'2026-12-10T01:10:20Z'}],version:3});
const copy=x=>structuredClone(x);
const json=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json'}});
const incoming=(path=base,auth='Bearer fake.jwt.signature',method='GET')=>
  new Request(path,{method,headers:auth?{Authorization:auth}:{}});
const policy=(GET,extra={})=>createRealtyReadBoundary({GET},{profile:'realty',tenantId:tenant,...extra});

test('the byte caps are the ones the review allows',()=>{
  assert.deepEqual(REALTY_READ_LIMITS,{room:98304,opportunity:32768});
});

test('a room is rebuilt from its listed fields only',()=>{
  const raw=room();raw.secret='x';raw.rows[0].email='buyer@example.invalid';raw.band[0].extra=1;raw.pipelines[0].id=7;
  assert.deepEqual(projectRealtyRead('room',raw),room());
});

test('a surprising room is refused whole',()=>{
  const bad=[r=>{r.total=1;},r=>{r.truncated=true;},r=>{r.rows[1].id=deal;},r=>{r.rows[0].pipelineKey='a b';},
    r=>{r.rows[0].likelihood={percent:101,source:'stage'};},r=>{r.rows[0].nextFollowUpOn='2026-02-30';},
    r=>{r.rows[0].name='bad\u0000name';},r=>{r.pipeline='../x';},r=>{r.band[1].key='buyers';},
    r=>{r.rows=Array.from({length:201},()=>r.rows[0]);r.total=201;},r=>{r.rows[0].overdue='no';}];
  for(const change of bad){const r=room();change(r);assert.equal(projectRealtyRead('room',r),null);}
  const truncated=room();truncated.total=250;truncated.truncated=true;
  assert.deepEqual(projectRealtyRead('room',truncated),truncated);
});

test('an opportunity must be the one asked for and is rebuilt from its listed fields',()=>{
  const raw=opportunity();raw.internal='x';raw.people[0].email='buyer@example.invalid';raw.timeline[0].actor='someone';
  assert.deepEqual(projectRealtyRead('opportunity',raw,deal),opportunity());
  assert.equal(projectRealtyRead('opportunity',opportunity(),other),null);
  assert.equal(projectRealtyRead('opportunity',opportunity()),null);
  const bad=[o=>{o.outcome='maybe';},o=>{o.version=0;},o=>{o.milestones[0].state='soon';},
    o=>{o.people[0].others[0].id=deal;},o=>{o.timeline[0].at='yesterday';},o=>{o.path[1].key='new';},
    o=>{o.people.push(copy(o.people[0]));},o=>{o.nextStep='x'.repeat(10001);}];
  for(const change of bad){const o=opportunity();change(o);assert.equal(projectRealtyRead('opportunity',o,deal),null);}
});

test('the boundary is Realty only, exact paths, no query, bearer present',async()=>{
  const GET=()=>{throw new Error('must not reach Django');};
  assert.throws(()=>createRealtyReadBoundary({GET},{profile:'saas',tenantId:tenant}));
  assert.throws(()=>policy(GET,{limits:{room:200000,opportunity:32768}}));
  const b=policy(GET);
  for(const path of [base+'?pipeline=buyers',base+'x/',base+`${deal}/extra/`,base.replace(tenant,other),
    base.replace('/ext/realty/','/ext/saas/'),base.slice(0,-1)])
    assert.equal((await b.GET(incoming(path))).status,404,path);
  assert.equal((await b.GET(incoming(base,null))).status,401);
  assert.equal((await b.GET(incoming(base,'Bearer fake.jwt.signature','POST'))).status,404);
});

test('the boundary passes only a projected answer and generic refusals',async()=>{
  const ok=await policy(async()=>json({...room(),leak:'x'})).GET(incoming());
  assert.equal(ok.status,200);
  assert.equal(ok.headers.get('cache-control'),'private, no-store');
  assert.deepEqual(await ok.json(),room());
  const one=await policy(async()=>json(opportunity())).GET(incoming(base+`${deal}/`));
  assert.deepEqual(await one.json(),opportunity());
  for(const [status,want] of [[401,401],[403,403],[406,406],[500,503],[404,503]]){
    const r=await policy(async()=>json({detail:'raw upstream detail'},status)).GET(incoming());
    assert.equal(r.status,want);
    assert.ok(!(await r.text()).includes('raw upstream'));
  }
  assert.equal((await policy(async()=>{throw new Error('down');}).GET(incoming())).status,503);
  assert.equal((await policy(async()=>json({...room(),total:'2'})).GET(incoming())).status,503);
  const big=room();big.rows[0].name='x'.repeat(250);
  assert.equal((await policy(async()=>json(big),{limits:{room:256,opportunity:32768}}).GET(incoming())).status,503);
});

test('nothing admits these reads yet: not mounted, not in a reviewed list',()=>{
  const route=readFileSync(new URL('../../app/api/apix/crm/[...path]/route.ts',import.meta.url),'utf8');
  const reviewed=readFileSync(new URL('../../app/_lib/gateway/reviewed-operations.ts',import.meta.url),'utf8');
  assert.ok(!route.includes('realty-read-projection'));
  assert.ok(!/ext\/realty|deal-room|realty_deal_room/.test(reviewed));
});
