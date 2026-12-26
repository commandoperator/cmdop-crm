import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync, readdirSync } from 'node:fs';
import {
  createSalesTableBoundary, projectSalesTable, salesTableQuery, SALES_TABLE_LIMITS,
} from '../../app/_lib/gateway/sales-table-projection.mjs';

// Synthetic data, shaped as cmdop_crm/crm/apps/sales/api.py DealTableView answers.
const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const a='44444444-4444-4444-8444-444444444444';
const b='66666666-6666-4666-8666-666666666666';
const base=`https://crm.example.test/api/apix/crm/tenants/${tenant}/projects/${project}/sales/deals/`;
const deal=(id,extra={})=>({id,name:'Example villa',stage:'viewing',budgetBand:'400-500k',closeProbability:72,
  probabilityReason:'Pre-approved',nextFollowUpOn:'2026-12-18',closingOn:null,onHoldUntil:null,area:'Example bay',
  product:['villa'],nextStep:'Second\nviewing',version:2,...extra});
const page=()=>({pipeline:'buyers',total:2,deals:[deal(a),deal(b,{name:'Example flat',closeProbability:null})],nextCursor:null});
const all=salesTableQuery('');
const json=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json'}});
const incoming=(url=base,auth='Bearer fake.jwt.signature',method='GET')=>
  new Request(url,{method,headers:auth?{Authorization:auth}:{}});
const policy=(GET,extra={})=>createSalesTableBoundary({GET},{tenantId:tenant,...extra});

test('the bounds are the ones Django keeps and the review allows',()=>{
  assert.deepEqual(SALES_TABLE_LIMITS,{rows:50,search:100,cell:500,bytes:131072});
});

test('the query is exact: each reviewed parameter once, in its shape',()=>{
  assert.deepEqual(all,{pipeline:null,q:'',outcome:'open',limit:50,after:null});
  assert.deepEqual(salesTableQuery(`?pipeline=buyers&q=harbor%20ruth&outcome=all&limit=20&after=${a}`),
    {pipeline:'buyers',q:'harbor ruth',outcome:'all',limit:20,after:a});
  for(const bad of ['?x=1','?q=a&q=b','?q=','?q=%20','?q=a%00b',`?q=${'x'.repeat(101)}`,'?outcome=won','?limit=0',
    '?limit=01','?limit=51','?limit=x','?after=nope','?after=AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA','?pipeline=a/b'])
    assert.equal(salesTableQuery(bad),null,bad);
});

test('a page is rebuilt from its listed fields only',()=>{
  const raw=page();raw.secret='x';raw.deals[0].email='buyer@example.invalid';raw.deals[1].participants=['x'];
  assert.deepEqual(projectSalesTable(raw,all),page());
  assert.deepEqual(projectSalesTable({pipeline:'',total:0,deals:[],nextCursor:null},all),
    {pipeline:'',total:0,deals:[],nextCursor:null});
});

test('a surprising page is unavailable, never half a page',()=>{
  const broken=[
    x=>{x.deals[0].closeProbability=101;}, x=>{x.deals[0].stage='Viewing room';}, x=>{x.deals[0].nextStep='x'.repeat(501);},
    x=>{x.deals[0].nextFollowUpOn='2026-02-30';}, x=>{x.deals[0].product=[1];}, x=>{x.deals[0].name='';},
    x=>{x.deals[1].id=a;}, x=>{x.total=1;}, x=>{x.total=3;}, x=>{x.nextCursor=b;}, x=>{x.pipeline='sellers';},
    x=>{x.deals[0].version=0;}, x=>{x.deals[0].name='a\u0000b';},
  ];
  for(const change of broken){
    const raw=page();change(raw);
    assert.equal(projectSalesTable(raw,salesTableQuery('?pipeline=buyers')),null,String(change));
  }
  // A cursor only for a full page, naming its last row; a longer page than asked for is refused.
  const full=page();full.total=5;full.nextCursor=b;
  assert.deepEqual(projectSalesTable(full,salesTableQuery('?limit=2')).nextCursor,b);
  assert.equal(projectSalesTable(full,salesTableQuery('?limit=3')),null);
  assert.equal(projectSalesTable(page(),salesTableQuery('?limit=1')),null);
  assert.equal(projectSalesTable({pipeline:'',total:0,deals:[],nextCursor:null},salesTableQuery('?pipeline=buyers')),null);
});

test('the boundary refuses before Django and passes only a rebuilt page',async()=>{
  let calls=0;
  const p=policy(async()=>{calls++;return json(page());});
  assert.equal((await p.GET(incoming(`${base}?x=1`))).status,400);
  assert.equal((await p.GET(incoming(base.replace(tenant,'99999999-9999-4999-8999-999999999999')))).status,404);
  assert.equal((await p.GET(incoming(base,null))).status,401);
  assert.equal((await p.GET(incoming(base,'Bearer fake.jwt.signature','POST'))).status,404);
  assert.equal(calls,0);
  const ok=await p.GET(incoming(`${base}?q=example`));
  assert.equal(ok.status,200);
  assert.equal(ok.headers.get('Cache-Control'),'private, no-store');
  assert.deepEqual(await ok.json(),page());
  for(const [status,expected] of [[401,401],[403,403],[404,503],[500,503]]){
    const r=await policy(async()=>json({detail:'Sales read not permitted for tenant x'},status)).GET(incoming());
    assert.equal(r.status,expected);
    assert.doesNotMatch(await r.text(),/tenant x/);
  }
  const odd=await policy(async()=>json({...page(),total:-1})).GET(incoming());
  assert.equal(odd.status,503);
  assert.throws(()=>createSalesTableBoundary({GET(){}},{tenantId:tenant,maxBytes:SALES_TABLE_LIMITS.bytes+1}),/cannot grow/);
});

test('the candidate is not mounted and not in any reviewed list',()=>{
  const reviewed=readFileSync(new URL('../../app/_lib/gateway/reviewed-operations.ts',import.meta.url),'utf8');
  assert.doesNotMatch(reviewed,/sales\/deals\/'|crm_sales_deals\b|sales-table/);
  const routes=new URL('../../app/api/',import.meta.url);
  const sources=[];
  const walk=dir=>{for(const e of readdirSync(dir,{withFileTypes:true})){
    const next=new URL(e.name+(e.isDirectory()?'/':''),dir);
    if(e.isDirectory())walk(next);else if(/\.(m?[jt]sx?)$/.test(e.name))sources.push(readFileSync(next,'utf8'));}};
  walk(routes);
  assert.ok(sources.length>0);
  assert.equal(sources.some(s=>/sales-table-projection/.test(s)),false);
});
