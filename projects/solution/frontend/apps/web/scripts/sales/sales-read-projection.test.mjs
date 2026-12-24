import assert from 'node:assert/strict';
import test from 'node:test';
import { SalesAccess } from '../../app/_lib/api/generated/models/salesAccess.zod.ts';
import { LeadDetail } from '../../app/_lib/api/generated/models/leadDetail.zod.ts';
import { DealDetail } from '../../app/_lib/api/generated/models/dealDetail.zod.ts';
import { projectSalesRead, createSalesReadBoundary, SALES_READ_LIMITS } from '../../app/_lib/gateway/sales-read-projection.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const lead='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';
const contact='55555555-5555-4555-8555-555555555555';
const base=`https://crm.example.test/api/apix/crm/tenants/${tenant}/projects/${project}/sales/`;
const paths={access:base+'access/',lead:base+`leads/${lead}/`,deal:base+`deals/${deal}/`};
const grant=()=>({read:true,change:true,final:false,viewerId:'reader-1',tenantId:'11111111-1111-4111-8111-111111111111',projectId:'22222222-2222-4222-8222-222222222222',accessRevision:'a'.repeat(64)});
const leadDetail=()=>({lead:{id:lead,name:'Test customer',status:'qualified',receivedAt:'2026-12-10T01:10:20Z',
  source:'web',form:'Example signup',intakeEmail:'test@example.invalid',contactId:contact,dealId:null,version:3},
  intakePhone:'+1 000 000 0000',intakeCompany:'Example buyer',message:'Example\nSynthetic inquiry',
  adConsent:null,nextStepOn:'2026-12-10',contactChannel:'telegram',contactHandle:'@sample',details:{country:'DE'},replySubject:'Re: access',replyText:'Hello,\nthank you.',replyAuthor:'AI assistant',replyPreparedAt:'2026-12-10T01:10:20Z',doNotContact:false,match:null,pipelines:[]});
const dealDetail=()=>({deal:{id:deal,name:'Example property',stage:'new',budgetBand:'100k-200k',
  closeProbability:45,nextFollowUpOn:'2026-12-10',version:4},pipeline:'buyers',outcome:'open',
  nextStep:'Call after review',stageEvidence:'Not emailed',closingOn:null,onHoldUntil:null,
  product:['property'],area:'Example island',probabilityReason:'Buyer inquiry',
  participants:[{contactId:contact,name:'Test buyer',role:'client'}],
  history:[{id:1,fromStage:null,toStage:'new',evidence:'Synthetic record',at:'2026-12-10T01:10:20Z',reverses:null}],
  leadIds:[lead]});
const copy=x=>structuredClone(x);
const reject=(kind,value,id)=>assert.equal(projectSalesRead(kind,value,id),null);
const incoming=(path=paths.access,auth='Bearer fake.jwt.signature',method='GET')=>
  new Request(path,{method,headers:auth?{Authorization:auth}:{} });
const json=(value,status=200,extra={})=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json',...extra}});
const policy=(GET,extra={})=>createSalesReadBoundary({GET},{profile:'realty',tenantId:tenant,...extra});
async function expect(r,status,value) {
 assert.equal(r.status,status,await r.clone().text());
 assert.equal(r.headers.get('cache-control'),'private, no-store');
 assert.equal(r.headers.get('vary'),'Authorization, Accept');
 assert.equal(r.headers.get('set-cookie'),null);
 assert.equal(r.headers.get('x-secret'),null);
 assert.deepEqual(await r.json(),value);
}

test('generated read schemas and upper byte limits remain separately reviewed',()=>{
 assert.deepEqual(SALES_READ_LIMITS,{access:4096,lead:65536,deal:131072});
 assert.ok(SalesAccess.safeParse(grant()).success);
 assert.ok(LeadDetail.safeParse(leadDetail()).success);
 assert.ok(DealDetail.safeParse(dealDetail()).success);
});

test('SalesAccess never invents a permission or copies extra backend grants',()=>{
 assert.deepEqual(projectSalesRead('access',{...grant(),admin:true,secret:'hidden'}),grant());
 for(const g of [{read:false,change:false,final:false},{read:true,change:false,final:true},
   {read:true,change:'yes',final:false},{read:true,change:null,final:false},{viewerId:''},{tenantId:'x'},{accessRevision:'A'.repeat(64)}])
   reject('access',{...grant(),...g});
 reject('access',{read:true,change:true,final:false});
});

test('LeadDetail retains the authorized projected facts and drops every extra nested field',()=>{
 const raw=leadDetail();raw.privateSource='not exposed';raw.lead.secret='not exposed';
 assert.deepEqual(projectSalesRead('lead',raw,lead),leadDetail());
 reject('lead',raw,deal);
 reject('lead',raw,undefined);
});

test('LeadDetail fails closed on malformed ID, status, date, version and unexpected values',()=>{
 const changes=[
  x=>x.lead.id='aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'.toUpperCase(),x=>x.lead.status='new_status',
  x=>x.lead.receivedAt='not-a-datetime',x=>x.lead.version=0,
  x=>x.lead.source='x'.repeat(256),x=>x.lead.name='hello\nforged',
  x=>x.intakePhone='x'.repeat(129),x=>x.message='x'.repeat(10001),
  x=>x.lead.intakeEmail='a'.repeat(255),x=>x.nextStepOn='2026-02-30',
 ];
 for(let i=0;i<changes.length;i++){const raw=leadDetail();changes[i](raw);assert.equal(projectSalesRead('lead',raw,lead),null,`change ${i}`);}
});

test('DealDetail releases exact bounded fields, dropping surplus history/private notes',()=>{
 const raw=dealDetail();raw.privateInternal='do not leak';raw.deal.customerToken='do not leak';
 raw.participants[0].token='secret';raw.history[0].privateActor='name hidden';
 assert.deepEqual(projectSalesRead('deal',raw,deal),dealDetail());
 reject('deal',raw,lead);
});

test('DealDetail refuses malformed enumeration, stage identity, calendar and free text over caps',()=>{
 const changes=[
  x=>x.deal.id=lead,x=>x.deal.version=0,x=>x.deal.closeProbability=101,
  x=>x.deal.nextFollowUpOn='2026-02-30',x=>x.closingOn='2026-02-30',
  x=>x.outcome='other',x=>x.pipeline='x'.repeat(65),
  x=>x.nextStep='x'.repeat(10001),x=>x.area='x'.repeat(256),
  x=>x.history[0].toStage='x'.repeat(65),x=>x.participants[0].role='x'.repeat(65),
  x=>x.product=['x'.repeat(256)],
 ];
 for(let i=0;i<changes.length;i++){const raw=dealDetail();changes[i](raw);assert.equal(projectSalesRead('deal',raw,deal),null,`change ${i}`);}
});

test('DealDetail rejects duplicate relation/event rows or unexpectedly large arrays',()=>{
 const changes=[
  x=>x.participants.push(copy(x.participants[0])),
  x=>x.history.push(copy(x.history[0])),
  x=>x.leadIds.push(lead),
  x=>x.history[0].id=0,
  x=>x.history[0].reverses=-1,
  x=>x.participants[0].name=' ',
  x=>x.product=Array.from({length:33},()=> 'item'),
  x=>x.history=Array.from({length:101},(_,i)=>({...x.history[0],id:i+1})),
  x=>x.participants=Array.from({length:101},(_,i)=>({...x.participants[0],role:'role'+i})),
 ];
 for(let i=0;i<changes.length;i++){const raw=dealDetail();changes[i](raw);assert.equal(projectSalesRead('deal',raw,deal),null,`change ${i}`);}
});

test('bounded GET returns only the correct redacted response, no private upstream headers',async()=>{
 let now=grant();let calls=0;
 const gate=policy(async()=>{calls++;return json({...now,customerSecret:'hidden'},200,{
   'set-cookie':'session=secret','x-secret':'hidden','cache-control':'public,max-age=3600'});});
 await expect(await gate.GET(incoming()),200,grant());
 now=leadDetail();await expect(await gate.GET(incoming(paths.lead)),200,leadDetail());
 now=dealDetail();await expect(await gate.GET(incoming(paths.deal)),200,dealDetail());
 assert.equal(calls,3);
});

test('foreign tenants and unlisted methods, queries, lists and mutable commands deny before fetch',async()=>{
 let calls=0;const gate=policy(async()=>{calls++;return json(grant());});
 const invalid=[paths.access.replace(tenant,lead),paths.access+'?ids=',paths.lead+'?after=bad',
  paths.deal.replace(deal,'bad-id'),paths.access.replace('/sales/access/','/sales/board/'),
  paths.access.replace('/sales/access/','/sales/leads/'),paths.access.replace('/sales/access/','/sales/leads/'+lead+'/convert/'),
  paths.access.replace('/api/apix','/apix')];
 for(const p of invalid) {
  await expect(await gate.GET(incoming(p)),404,{detail:'Not found.'});
 }
 await expect(await gate.GET(incoming(paths.access,null)),401,{detail:'Authentication required.'});
 for(const method of ['POST','PUT','PATCH','DELETE','HEAD','OPTIONS'])
  await expect(await gate.GET(incoming(paths.access,'Bearer fake',method)),404,{detail:'Not found.'});
 assert.equal(calls,0);
});

test('a syntactically valid bearer is not JWT authorization; neutral downstream 401/403/406/503',async()=>{
 for(const [code,status,expected] of [[401,401,{detail:'Authentication required.'}],
  [403,403,{detail:'Sales unavailable.'}],[406,406,{detail:'JSON response required.'}],
  [500,503,{detail:'Sales service unavailable.'}],[404,503,{detail:'Sales service unavailable.'}]]) {
  const gate=policy(async()=>json({serverSecret:'private'},code,{'set-cookie':'forbidden'}));
  await expect(await gate.GET(incoming(paths.access)),status,expected);
 }
});

test('non-JSON, missing body, invalid JSON, oversized declared and streamed bodies refuse',async()=>{
 const bad=[new Response('<html>hidden</html>',{headers:{'content-type':'text/html'}}),
  new Response(null,{status:200,headers:{'content-type':'application/json'}}),
  new Response('not json',{headers:{'content-type':'application/json'}}),
  new Response('{}',{headers:{'content-type':'application/json','content-length':'50000'}}),
  new Response('x'.repeat(5000),{headers:{'content-type':'application/json'}})];
 for(const body of bad) await expect(await policy(async()=>body).GET(incoming()),503,{detail:'Sales service unavailable.'});
});

test('bounded stream deadline refuses indefinitely stalled body without partial exposure',async()=>{
 const body=new ReadableStream({start(){}});
 const gate=policy(async()=>new Response(body,{headers:{'content-type':'application/json'}}),{responseTimeoutMs:25});
 await expect(await gate.GET(incoming()),503,{detail:'Sales service unavailable.'});
});

test('response cap cannot be widened and no missing profile or tenant can instantiate the policy',()=>{
 for(const extra of [{profile:'core'},{tenantId:'bad'},{tenantId:'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'.toUpperCase()},
   {limits:{access:4097,lead:65536,deal:131072}},
   {limits:{access:4096,lead:65537,deal:131072}},
   {responseTimeoutMs:6000},{responseTimeoutMs:0}])
  assert.throws(()=>policy(async()=>json(grant()),extra));
 assert.throws(()=>createSalesReadBoundary(null,{profile:'realty',tenantId:tenant}));
});
