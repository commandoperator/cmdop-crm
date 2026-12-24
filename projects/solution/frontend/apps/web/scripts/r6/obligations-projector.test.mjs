import assert from 'node:assert/strict';
import test from 'node:test';
import { Obligations } from '../../app/_lib/api/generated/models/obligations.zod.ts';
import {
  projectObligations, createObligationsReadBoundary, OBLIGATIONS_MAX_BYTES,
  OBLIGATIONS_MAX_ITEMS,
} from '../../app/_lib/gateway/obligations-read.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const person='33333333-3333-4333-8333-333333333333';
const mailId='44444444-4444-4444-8444-444444444444';
const dealId='55555555-5555-4555-8555-555555555555';
const url=`https://crm.test/api/apix/crm/tenants/${tenant}/projects/${project}/workspace/obligations/`;
const source=(id,coverage='complete',truncated=false)=>({id,kinds:id==='mail'?['reply','waiting']:id==='deals'?['followup']:['promised','waiting'],coverage,truncated});
const mail=(id=mailId)=>({id:`mail:${id}`,kind:'reply',sourceId:'mail',contactId:person,contactName:'Тестовый контакт',dealId:null,dealName:null,dueOn:null,revision:'1'});
const deal=(id=dealId)=>({id:`deals:${id}`,kind:'followup',sourceId:'deals',contactId:person,contactName:'Тестовый контакт',dealId:id,dealName:'Тестовая сделка',dueOn:'2026-12-10',revision:'3'});
const baseline=()=>({today:'2026-12-10',sources:[source('mail','incomplete'),source('deals'),source('tasks','unavailable')],items:[mail(),deal()]});
const copy=x=>structuredClone(x);
const rejected=x=>assert.equal(projectObligations(x),null);
const request=(path=url,headers={Authorization:'Bearer synthetic.jwt.signature'},method='GET')=>
  new Request(path,{method,headers});
const json=(payload,status=200,headers={})=>new Response(JSON.stringify(payload),{status,headers:{'content-type':'application/json',...headers}});
const gate=(get=async()=>json(baseline()),options={})=>createObligationsReadBoundary({GET:get},{profile:'realty',tenantId:tenant,...options});
const expect=async(response,status,payload)=>{
  assert.equal(response.status,status,await response.clone().text());
  assert.equal(response.headers.get('cache-control'),'private, no-store');
  assert.equal(response.headers.get('vary'),'Authorization, Accept');
  assert.equal(response.headers.get('set-cookie'),null);
  assert.deepEqual(await response.json(),payload);
};

test('one current server fact becomes an exact schema-valid three-source projection',()=>{
  const upstream=baseline();upstream.customerSecret='never expose';upstream.sources[0].sourceSecret='never expose';
  upstream.items[0].privateIdentity={email:'hidden'};upstream.items[1].token='hidden';
  const output=projectObligations(upstream);
  assert.deepEqual(output,baseline());
  assert.equal(Obligations.safeParse(output).success,true);
  assert.deepEqual(OBLIGATIONS_MAX_ITEMS,{mail:200,deals:200,tasks:0});
  assert.equal(OBLIGATIONS_MAX_BYTES,262144);
});

test('coverage is never silently interpreted as known empty, unknown source or extra permission',()=>{
  const s=baseline();s.items=[];s.sources[0].coverage='unavailable';
  assert.ok(projectObligations(s)); // deals can still be read, mail remains unknown
  s.sources[1].coverage='unavailable';rejected(s); // no readable source is backend 403
  for(const change of [
    x=>x.sources[0].coverage='removed',x=>x.sources[1].coverage='incomplete',
    x=>x.sources[2].coverage='complete',x=>x.sources[2].truncated=true,
    x=>x.sources[1].id='owner-private',x=>x.sources[0].kinds.push('waiting'),
    x=>x.sources.reverse(),x=>x.sources.pop(),x=>x.sources.push(source('unknown')),
  ]) {const x=baseline();change(x);rejected(x);}
});

test('unavailable sources cannot publish a row even when its id and name look valid',()=>{
  const x=baseline();x.sources[0].coverage='unavailable';rejected(x);
  const y=baseline();y.sources[1].coverage='unavailable';rejected(y);
  const z=baseline();z.items.push({...mail(),kind:'promised',sourceId:'tasks',id:'tasks:'+person});rejected(z);
});

test('calendar day and per-row due date are real Gregorian dates, not strings that only match a regex',()=>{
  for(const day of ['2026-02-30','2026-13-01','2026-00-10','2026-12-32','2026-2-10','999-12-01','2000-02-30','',null]){
    const x=baseline();x.today=day;rejected(x);
    const y=baseline();y.items[1].dueOn=day;rejected(y);
  }
  const leap=baseline();leap.today='2024-02-29';leap.items[1].dueOn='2024-02-29';assert.ok(projectObligations(leap));
  const mailDue=baseline();mailDue.items[0].dueOn='2026-02-30';rejected(mailDue);
  const dealNoDay=baseline();dealNoDay.items[1].dueOn=null;rejected(dealNoDay);
});

test('source and kind correspondence, UUIDs, names, revision, duplicates and relation facts must match',()=>{
  const mutations=[
    x=>x.items[0].kind='followup',x=>x.items[0].sourceId='deals',
    x=>x.items[0].id='mail:not-a-uuid',x=>x.items[0].id='mail:aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'.toUpperCase(),
    x=>x.items[0].contactId='wrong',x=>x.items[0].contactId=null,
    x=>x.items[0].contactName=' ',x=>x.items[0].contactName='x'.repeat(256),
    x=>x.items[0].contactName='name\nprivate',
    x=>x.items[0].dealId=dealId,x=>x.items[0].dealName='Private',
    x=>x.items[0].revision='-1',x=>x.items[0].revision='100000000000000000000',
    x=>x.items[1].dealId=person,x=>x.items[1].dealName=null,x=>x.items[1].id='deals:'+mailId,
    x=>x.items.push(copy(x.items[0])),
  ];
  for(let i=0;i<mutations.length;i++){
    const x=baseline();mutations[i](x);assert.equal(projectObligations(x),null,'mutation '+i);
  }
});

test('Django mail summaries include senders before a People match and after our reply',()=>{
  const incoming={...mail(),contactId:null,contactName:'Ann',dueOn:'2026-12-10'};
  const waiting={...mail(person),kind:'waiting',contactId:null,contactName:'Our office'};
  const current=baseline();
  current.items=[incoming,waiting];
  current.sources[0].truncated=true; // A short page after snoozing is still incomplete.
  assert.deepEqual(projectObligations(current),current);
  assert(Obligations.safeParse(projectObligations(current)).success);
  for(const row of [
    {...incoming,contactName:null}, {...incoming,contactName:'a\nprivate'},
    {...waiting,contactId:person}, {...waiting,dueOn:incoming.dueOn}, {...waiting,contactName:''},
  ]) rejected({...current,items:[row]});
});

test('both mail pages are bounded independently and the visible page retains the polled conversations',()=>{
  const uuid=i=>'00000000-0000-4000-8000-'+String(i).padStart(12,'0');
  const current=baseline();
  const replies=Array.from({length:200},(_,i)=>mail(uuid(i)));
  const threads=Array.from({length:120},(_,i)=>({...mail(uuid(i+200)),dueOn:current.today}));
  current.items=[...replies,...threads,deal()];
  const projected=projectObligations(current);
  assert.deepEqual(projected.items,[...replies.slice(0,80),...threads,deal()]);
  assert.equal(projected.sources[0].truncated,true);
  assert.equal(current.sources[0].truncated,false);
  const many=Array.from({length:201},(_,i)=>({...mail(uuid(i+200)),dueOn:current.today}));
  assert.equal(projectObligations({...current,items:many.slice(0,200)}).items.length,200);
  rejected({...current,items:many});
  current.items[199].revision='invalid';
  rejected(current);
});

test('strict 200/200 cap, truthful truncation and 400 total, without rejecting 255-codepoint names',()=>{
  const uuid=i=>'00000000-0000-4000-8000-'+String(i).padStart(12,'0');
  const a=baseline();a.items=[];
  for(let i=1;i<=200;i++){a.items.push(mail(uuid(i)));a.items.push(deal(uuid(500+i)));}
  a.sources[0].truncated=true;a.sources[1].truncated=true;
  assert.equal(projectObligations(a).items.length,400);
  const extra=copy(a);extra.items.push(mail(uuid(999)));rejected(extra);
  const tooManyMail=copy(a);tooManyMail.items=Array.from({length:201},(_,i)=>mail(uuid(i+1)));rejected(tooManyMail);
  const unicode=baseline();unicode.items[0].contactName='🌳'.repeat(255);
  assert.ok(projectObligations(unicode));
});

test('bounded runtime GET uses exact project/tenant, Bearer and denies all query, writes and foreign scope before fetch',async()=>{
  let calls=0;
  const read=gate(async()=>{calls++;return json(baseline());});
  for(const invalid of [url.replace(tenant,person),url.replace(project,'bad'),
    url.replace('/workspace/obligations/','/assistant/threads/'),
    url.replace(/^https:\/\/crm\.test\/api/,'https://crm.test'),url+'?ids=',url+'?limit=1',url+'?x=1&x=2'])
    await expect(await read.GET(request(invalid)),404,{detail:'Not found.'});
  await expect(await read.GET(request(url,{},'GET')),401,{detail:'Authentication required.'});
  await expect(await read.GET(request(url,{},'POST')),404,{detail:'Not found.'});
  assert.equal(calls,0);
});

test('upstream JWT expiry and revoked grant remain Django decisions, without leaking backend body',async()=>{
  for(const [status,expected,responseValue] of [
    [401,401,{detail:'Authentication required.'}],
    [403,403,{detail:'Obligations unavailable.'}],
    [406,406,{detail:'JSON response required.'}],
    [500,503,{detail:'Obligations unavailable.'}],
  ]) {
    const result=await gate(async()=>json({serverError:'sensitive',token:'never'},status,{ 'set-cookie':'back=secret','x-secret':'backend' })).GET(request());
    await expect(result,expected,responseValue);
  }
});

test('bounded streaming rejects oversized data, fake Content-Length, invalid JSON and wrong media type',async()=>{
  for(const upstream of [
    new Response('x'.repeat(270000),{headers:{'content-type':'application/json'}}),
    new Response('{}',{headers:{'content-type':'application/json','content-length':'262145'}}),
    new Response('{}',{headers:{'content-type':'application/json','content-length':'NAN'}}),
    new Response('not json',{headers:{'content-type':'application/json'}}),
    new Response('<html>private</html>',{headers:{'content-type':'text/html'}}),
    new Response(null,{status:200,headers:{'content-type':'application/json'}}),
  ]) {
    await expect(await gate(async()=>upstream).GET(request()),503,{detail:'Obligations unavailable.'});
  }
});

test('streamed oversized response rejects even without Content-Length',async()=>{
  const body=new ReadableStream({start(c){c.enqueue(new Uint8Array(8192));c.enqueue(new Uint8Array(262144));c.close();}});
  await expect(await gate(async()=>new Response(body,{headers:{'content-type':'application/json'}})).GET(request()),503,{detail:'Obligations unavailable.'});
});

test('the body-read deadline kills a stalled upstream without a background promise',async()=>{
  const body=new ReadableStream({start(){ /* no bytes ever arrive */ }});
  await expect(await gate(async()=>new Response(body,{headers:{'content-type':'application/json'}}),{responseTimeoutMs:25}).GET(request()),503,{detail:'Obligations unavailable.'});
});

test('fixture response survives the actual generated strict Zod model and never exports extra fields',async()=>{
  const upstream=baseline();upstream.items[1].privateNegotiation='never';
  const output=await gate(async()=>json(upstream,200,{'set-cookie':'private-cookie','x-debug':'secret'})).GET(request());
  await expect(output,200,baseline());
  assert.equal(Obligations.safeParse(baseline()).success,true);
});

test('invalid server configuration cannot silently widen the cap or omit a tenant',()=>{
  for(const opt of [{profile:'core'},{tenantId:'wrong'},{tenantId:'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'.toUpperCase()},
    {maxResponseBytes:999999},{maxResponseBytes:0},{responseTimeoutMs:0},{responseTimeoutMs:6000}])
    assert.throws(()=>gate(undefined,opt));
  assert.throws(()=>createObligationsReadBoundary(null,{profile:'saas',tenantId:tenant}));
});
