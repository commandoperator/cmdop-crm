import assert from 'node:assert/strict';
import test from 'node:test';
import { LeadPage } from '../../app/_lib/api/generated/models/leadPage.zod.ts';
import { Board } from '../../app/_lib/api/generated/models/board.zod.ts';
import { parseSalesListQuery, projectSalesList, createSalesListBoundary, SALES_LIST_LIMITS } from '../../app/_lib/gateway/sales-list-projection.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const lead='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';
const contact='55555555-5555-4555-8555-555555555555';
const base=`https://crm.example.test/api/apix/crm/tenants/${tenant}/projects/${project}/sales/`;
const leadCard=(id=lead)=>({id,name:'Example lead',status:'new',receivedAt:'2026-12-10T10:00:00Z',
  source:'web',form:'Lead form',intakeEmail:'synthetic@example.invalid',contactId:contact,dealId:null,version:3});
const dealCard=(id=deal)=>({id,name:'Example listing',stage:'new',budgetBand:'100k-200k',
  closeProbability:40,nextFollowUpOn:'2026-12-10',version:2});
const leadPage=()=>({leads:[leadCard()],nextCursor:null});
const board=()=>({pipeline:'buyers',pipelines:[{key:'buyers',name:'Buyers'}],stages:[
  {key:'new',name:'New leads',outcome:'open',weight:20,count:1,withBudget:1,deals:[dealCard()],truncated:false},
]});
const clone=x=>structuredClone(x);
const reject=(kind,x,q)=>assert.equal(projectSalesList(kind,x,q),null);
const request=(path=base+'leads/',token='Bearer synthetic.jwt.signature',method='GET')=>
 new Request(path,{method,headers:token?{Authorization:token}:{}});
const respond=(value,status=200,headers={})=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json',...headers}});
const gate=(GET,extra={})=>createSalesListBoundary({GET},{profile:'realty',tenantId:tenant,...extra});
async function check(response,status,payload) {
 assert.equal(response.status,status,await response.clone().text());
 assert.equal(response.headers.get('cache-control'),'private, no-store');
 assert.equal(response.headers.get('set-cookie'),null);
 assert.equal(response.headers.get('vary'),'Authorization, Accept');
 assert.deepEqual(await response.json(),payload);
}

test('read caps are independently bounded and preserve the source page size',()=>{
 assert.deepEqual(SALES_LIST_LIMITS,{leads:{items:50,bytes:131072},board:{stages:64,pipelines:24,perStage:25,bytes:262144}});
 assert.ok(LeadPage.safeParse(leadPage()).success);
 assert.ok(Board.safeParse(board()).success);
});

test('query parser accepts only source-compatible canonical status, limit and UUID cursor',()=>{
 for(const [raw,expected] of [
  ['', {status:null,limit:50,after:null}],['?status=qualified',{status:'qualified',limit:50,after:null}],
  ['?limit=1',{status:null,limit:1,after:null}],
  ['?status=converted&limit=50&after='+lead,{status:'converted',limit:50,after:lead}],
 ])assert.deepEqual(parseSalesListQuery('leads',raw),expected);
 assert.deepEqual(parseSalesListQuery('board',''),{pipeline:null});
 // Exactly one reviewed pipeline key may select a board.
 assert.deepEqual(parseSalesListQuery('board','?pipeline=buyers'),{pipeline:'buyers'});
 assert.deepEqual(parseSalesListQuery('board','?pipeline=sale_2-b'),{pipeline:'sale_2-b'});
});

test('query parser refuses free-text pipelines, duplicates, padding, encoding and unreviewed values',()=>{
 for(const raw of ['?pipeline=buyers','?pipeline=','?limit=100','?limit=0','?limit=01','?limit=1.0',
  '?limit=5&limit=5','?status=qualified&status=spam','?after=not-uuid','?limit=2%30',
  '?after=AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA', '?ids=','?foo=1','?limit=10+1','?status= new',
  '?limit=5#hash','?status=new&','?=x','?status=new=other']){
  assert.equal(parseSalesListQuery('leads',raw),null,raw);
 }
 for(const raw of ['?pipeline=','?foo=1','?pipeline=a&pipeline=b','?pipeline=a&foo=1','?pipeline=..','?pipeline=bad%20key',
  '?pipeline=-x','?pipeline='+'x'.repeat(65),'?pipeline=a=b','pipeline=a','?pipeline=a#x','?Pipeline=a'])
  assert.equal(parseSalesListQuery('board',raw),null,raw);
});

test('valid LeadPage is strictly projected, including nested extra fields',()=>{
 const raw=leadPage();raw.privateLabel='do not expose';raw.leads[0].internalMemo='do not expose';
 assert.deepEqual(projectSalesList('leads',raw,{status:null,limit:50,after:null}),leadPage());
});

test('cursor and page count are honest; no guessed next page or known zero',()=>{
 const q={status:null,limit:1,after:null};
 const exact=leadPage();exact.nextCursor=lead;
 assert.deepEqual(projectSalesList('leads',exact,q),exact);
 const missing=clone(exact);missing.nextCursor=null;reject('leads',missing,q);
 const tooFew=clone(exact);tooFew.leads=[];reject('leads',tooFew,q);
 const tooMany=clone(exact);tooMany.leads.push({...leadCard('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),receivedAt:'2026-12-09T10:00:00Z'});
 reject('leads',tooMany,q);
 const page=leadPage();page.nextCursor=lead;reject('leads',page,{status:null,limit:50,after:null});
 assert.deepEqual(projectSalesList('leads',{leads:[],nextCursor:null},{status:null,limit:50,after:null}),{leads:[],nextCursor:null});
});

test('LeadPage rejects extra/incorrect status, duplicates, sorting regressions and oversized intake',()=>{
 const changes=[
  x=>x.leads[0].status='spam',x=>x.leads[0].source='x'.repeat(65),
  x=>x.leads[0].intakeEmail='x'.repeat(255),x=>x.leads[0].version=0,
  x=>x.leads[0].receivedAt='not-a-timestamp',x=>x.leads[0].id='not-uuid',
  x=>x.leads.push(clone(x.leads[0])),
  x=>x.leads.unshift({...leadCard('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'),receivedAt:'2026-12-08T10:00:00Z'}),
 ];
 for(let i=0;i<changes.length;i++){
  const x=leadPage();changes[i](x);
  reject('leads',x,{status:'new',limit:50,after:null});
 }
});

test('Board with no enabled pipelines is known empty, and a configured one has exact stage facts',()=>{
 assert.deepEqual(projectSalesList('board',{pipeline:'',pipelines:[],stages:[]},{pipeline:null}),
   {pipeline:'',pipelines:[],stages:[]});
 const x=board();x.privateSource='discard';x.stages[0].privateCount=123;x.stages[0].deals[0].customerSecret='discard';
 assert.deepEqual(projectSalesList('board',x,{pipeline:null}),board());
});

test('Board refuses unknown pipeline selection or empty/foreign pipeline facts',()=>{
 const a=board();a.pipeline='sellers';reject('board',a,{pipeline:null});
 const b=board();b.pipelines.push({...b.pipelines[0]});reject('board',b,{pipeline:null});
 const c=board();c.stages[0].key='bad key';reject('board',c,{pipeline:null});
 const d=board();d.pipelines[0].name='x'.repeat(121);reject('board',d,{pipeline:null});
 const e=board();e.pipelines=[];reject('board',e,{pipeline:null});
 // A selected pipeline must come back as itself.
 reject('board',board(),{pipeline:'sellers'});
 const f=board();assert.deepEqual(projectSalesList('board',f,{pipeline:f.pipeline}),board());
});

test('Board stage count and truncation must agree with actual 25-deal server cap',()=>{
 const x=board();x.stages[0].count=26;
 reject('board',x,{pipeline:null}); // count mismatches or missing truncated flag
 x.stages[0].truncated=true;reject('board',x,{pipeline:null}); // only one deal, cannot pretend 25
 x.stages[0].deals=Array.from({length:25},(_,i)=>({...dealCard(`00000000-0000-4000-8000-${String(i+1).padStart(12,'0')}`)}));
 assert.equal(projectSalesList('board',x,{pipeline:null}).stages[0].count,26);
 const over=clone(x);over.stages[0].deals.push(dealCard('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'));reject('board',over,{pipeline:null});
 const wrong=clone(x);wrong.stages[0].withBudget=27;reject('board',wrong,{pipeline:null});
});

test('Board refuses foreign-stage deal IDs, duplicates, malformed dates, version and evidence',()=>{
 const changes=[
  x=>x.stages[0].deals[0].stage='wrong',x=>x.stages[0].deals[0].nextFollowUpOn='2026-02-30',
  x=>x.stages[0].deals[0].version=0,x=>x.stages[0].withBudget=2,
  x=>x.stages[0].count=-1,
  x=>x.stages.push({...clone(x.stages[0]),key:'other',name:'Other',deals:[clone(x.stages[0].deals[0])]}),
 ];
 for(let i=0;i<changes.length;i++){
  const x=board();changes[i](x);reject('board',x,{pipeline:null});
 }
});

test('actual bounded runtime replies expose only source-projected Board and LeadPage',async()=>{
 let raw=leadPage();let calls=0;
 const read=gate(async()=>{calls++;return respond({...raw,internalToken:'never'},200,{
    'set-cookie':'private','x-debug':'hidden','cache-control':'public'});});
 await check(await read.GET(request()),200,leadPage());
 raw=board();await check(await read.GET(request(base+'board/')),200,board());
 assert.equal(calls,2);
});

test('foreign tenant, unknown path/query, no Bearer or write method never fetches Django',async()=>{
 let calls=0;const read=gate(async()=>{calls++;return respond(leadPage());});
 const bad=[base.replace(tenant,contact)+'leads/',base+'leads/?limit=51',base+'leads/?ids=',
   base+'board/?pipeline=..',base+'board/?pipeline=a&pipeline=b',base+'deals/'+deal+'/stage/',base+'leads/'+lead+'/convert/',
   base+'leads/?limit=2&limit=3',base+'leads/?status=unknown',base+'leads/?after=wrong'];
 for(const path of bad)await check(await read.GET(request(path)),404,{detail:'Not found.'});
 await check(await read.GET(request(base+'leads/',null)),401,{detail:'Authentication required.'});
 await check(await read.GET(request(base+'leads/','Bearer fake','POST')),404,{detail:'Not found.'});
 assert.equal(calls,0);
});

test('backend JWT/revocation stays source-owned and all errors remain neutral, not leaked',async()=>{
 for(const [code,result,output] of [[401,401,{detail:'Authentication required.'}],
   [403,403,{detail:'Sales unavailable.'}],[406,406,{detail:'JSON response required.'}],
   [500,503,{detail:'Sales service unavailable.'}],[404,503,{detail:'Sales service unavailable.'}]]){
  const read=gate(async()=>respond({raw:'private'},code,{'set-cookie':'secret'}));
  await check(await read.GET(request()),result,output);
 }
});

test('invalid JSON, oversize stream, content-length forgery and bounded deadline fail closed',async()=>{
 for(const response of [new Response('bad',{headers:{'content-type':'application/json'}}),
   new Response('{}',{headers:{'content-type':'application/json','content-length':'999999'}}),
   new Response(null,{status:200,headers:{'content-type':'application/json'}}),
   new Response('<script>private</script>',{headers:{'content-type':'text/html'}}),
   new Response('x'.repeat(131100),{headers:{'content-type':'application/json'}})]){
  await check(await gate(async()=>response).GET(request()),503,{detail:'Sales service unavailable.'});
 }
 const stall=new ReadableStream({start(){}});
 await check(await gate(async()=>new Response(stall,{headers:{'content-type':'application/json'}}),
   {responseTimeoutMs:25}).GET(request()),503,{detail:'Sales service unavailable.'});
});

test('no configured tenant or widened body cap may instantiate the list boundary',()=>{
 for(const options of [{profile:'core'},{tenantId:'bad'},{tenantId:'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'.toUpperCase()},
   {maxLeadBytes:131073},{maxBoardBytes:262145},{responseTimeoutMs:0},{responseTimeoutMs:5001}]){
  assert.throws(()=>gate(async()=>respond(leadPage()),options));
 }
 assert.throws(()=>createSalesListBoundary(null,{profile:'realty',tenantId:tenant}));
});
