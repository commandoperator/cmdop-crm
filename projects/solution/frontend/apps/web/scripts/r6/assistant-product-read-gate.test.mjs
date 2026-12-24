/** actual PRODUCT Next16 one-route, four additional GETs default-OFF. */
import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {createApiProxyRoute,compileReviewedBrowserPolicy,reviewedOperationDigest} from '@djangocfg/nextjs/api-proxy';
import {GET,HEAD,OPTIONS,POST,PUT} from '../../app/api/apix/crm/[...path]/route.ts';
import {reviewedOperations,approvedSha256} from '../../app/_lib/gateway/reviewed-operations.ts';
import {sourceOnlyTwelveAssistantReadOperations,sourceOnlyAssistantReadOperations,
  approvedAC7b1aSha256} from '../../app/_lib/gateway/assistant-read-reviewed-operations.mjs';
import {createAssistantReadBoundary,projectAssistantRead,projectAssistantEvent,
  ASSISTANT_READ_LIMITS} from '../../app/_lib/gateway/assistant-read-projection.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const thread='33333333-3333-4333-8333-333333333333';
const run='44444444-4444-4444-8444-444444444444';
const foreign='55555555-5555-4555-8555-555555555555';
const origin='https://crm.example.test';
const root='/api/apix/crm/tenants/'+tenant+'/projects/'+project+'/assistant/';
const paths=[
  root+'access/',root+'threads/',root+'threads/'+thread+'/',
  root+'runs/'+run+'/events/?after=0',
];
const operations=['crm_assistant_access','crm_assistant_threads','crm_assistant_thread','crm_assistant_events'];
const flags=['CRM_WEB_PROFILE','CRM_WEB_TENANT_ID','CRM_WEB_PUBLIC_ORIGIN',
  'CRM_WEB_PROXY_VISITOR_SECRET','CRM_WEB_STAGE','CRM_WEB_ASSISTANT_HOST',
  'CRM_WEB_ASSISTANT_READS','CRM_WEB_SALES_HOST','CRM_WEB_SALES_MUTATIONS'];
const configured=()=>({
  CRM_WEB_PROFILE:'realty', CRM_WEB_TENANT_ID:tenant,
  CRM_WEB_PUBLIC_ORIGIN:origin,
  CRM_WEB_PROXY_VISITOR_SECRET:'only-synthetic-signer-no-real-secrets-12345',
  CRM_WEB_STAGE:'integration',
  CRM_WEB_ASSISTANT_HOST:'enabled',CRM_WEB_ASSISTANT_READS:'enabled',
});
function setup(t){
  const previous=Object.fromEntries(flags.map(f=>[f,process.env[f]]));
  Object.assign(process.env,configured());
  delete process.env.CRM_WEB_SALES_HOST;
  delete process.env.CRM_WEB_SALES_MUTATIONS;
  t.after(()=>{
    for(const [f,v] of Object.entries(previous)){
      if(v===undefined)delete process.env[f];else process.env[f]=v;
    }
  });
}
const request=(path,method='GET',headers={Authorization:'Bearer synthetic.jwt.token',Accept:'application/json'})=>
  new Request(origin+path,{method,headers});
const upstream=(data,status=200,headers={})=>new Response(JSON.stringify(data),{
  status,headers:{'content-type':'application/json',
    'Set-Cookie':'private-not-for-browser','x-internal-secret':'omit','Cache-Control':'public,max-age=600',...headers},
});
const e=(seq,kind,data)=>({seq,kind,data});
const eventFixtures=[
  e(1,'status',{state:'running'}),
  e(2,'text.delta',{text:'Synthetic client reply.'}),
  e(3,'done',{state:'answered'}),
];
const access=()=>({use:true,runner:'ready',engine:'claude',internalApiKey:'SHOULD_NOT_LEAK'});
const threads=()=>({threads:[{id:thread,title:'Daily briefing',
  engine:'claude',updatedAt:'2026-12-10T07:00:00+00:00',active:false,
  email:'secret@example.test'}],upstreamOnly:'never'});
const threadView=()=>({id:thread,title:'Daily briefing',engine:'claude',runs:[{
  id:run,threadId:thread,question:'Who needs a reply?',state:'answered',
  lastSeq:3,createdAt:'2026-12-10T07:00:00+00:00',
  approvals:[],events:eventFixtures,engineSessionId:'never-copied',
}],privateNotes:'never copied'});
const events=(after=0)=>({runId:run,state:'answered',lastSeq:3,
  events:eventFixtures.filter(x=>x.seq>after),rawToolOutput:'internal'});
const byPath=path=>{
  if(path.endsWith('/access/'))return access();
  if(path.endsWith('/threads/'))return threads();
  if(path.includes('/threads/'))return threadView();
  if(path.includes('/events/'))return events(Number(new URLSearchParams(path.split('?')[1]).get('after')));
  throw Error('unexpected upstream route '+path);
};
async function body(response,status=200){
  assert.equal(response.status,status,await response.clone().text());
  assert.equal(response.headers.get('cache-control'),'private, no-store');
  assert.equal(response.headers.get('vary'),'Authorization, Accept');
  assert.equal(response.headers.get('set-cookie'),null);
  assert.equal(response.headers.get('x-internal-secret'),null);
  return response.json();
}

test('literal independently reviewed 12 GET manifest leaves existing eight GET digest unchanged',()=>{
  assert.equal(reviewedOperations.length,8);
  assert.equal(approvedSha256,'606dea8c002cf4a590a191b5858f03dcfd8d7ea1291ff3a0ac4fa2a906afd36d');
  assert.equal(reviewedOperationDigest(reviewedOperations),approvedSha256);
  assert.equal(sourceOnlyTwelveAssistantReadOperations.length,12);
  assert.deepEqual(sourceOnlyTwelveAssistantReadOperations.slice(0,8),reviewedOperations);
  assert.equal(sourceOnlyAssistantReadOperations.length,4);
  assert.deepEqual(sourceOnlyAssistantReadOperations.map(x=>x.operationId),operations);
  assert.deepEqual(sourceOnlyAssistantReadOperations.map(x=>x.method),['GET','GET','GET','GET']);
  assert.equal(approvedAC7b1aSha256,'082952fa055f01e98f3b3a0dcb429b2fbed4afda45fda26f868f6e32fc3e1b71');
  assert.equal(reviewedOperationDigest(sourceOnlyTwelveAssistantReadOperations),approvedAC7b1aSha256);
  const policy=compileReviewedBrowserPolicy(sourceOnlyTwelveAssistantReadOperations,approvedAC7b1aSha256);
  paths.forEach((path,i)=>assert.equal(policy.admit('GET',path)?.operationId,operations[i]));
  for(const path of [
    root+'runs/'+run+'/events/?after=-1',
    root+'runs/'+run+'/events/?after=1000000000',
    root+'runs/'+run+'/events/?after=1&other=3',
    root+'runs/'+run+'/events/?after=1&after=2',
    root+'runs/'+run+'/events/?after=1.4',
    root+'threads/'+thread+'/?after=0',
    root+'ask/',root+'runs/'+run+'/stop/',
    '/api/apix/crm/assistant/mcp/',
  ])assert.equal(policy.admit('GET',path),null,path);
  for(const method of ['HEAD','OPTIONS','POST','PUT','PATCH','DELETE'])
    assert.equal(policy.admit(method,paths[1]),null);
  const mutated=structuredClone(sourceOnlyTwelveAssistantReadOperations);
  mutated[11].query.after.schema.maximum=2147483647;
  assert.throws(()=>compileReviewedBrowserPolicy(mutated,approvedAC7b1aSha256),/manifest differs/);
});

test('four PRODUCT GET requests remain 404 under every absent, wrong or lookalike integration flag',async t=>{
  setup(t);
  const upstreamFetch=t.mock.method(globalThis,'fetch',async()=>upstream({private:'not reached'}));
  for(const key of ['CRM_WEB_STAGE','CRM_WEB_ASSISTANT_HOST','CRM_WEB_ASSISTANT_READS']){
    const original=process.env[key];
    for(const value of [undefined,'','1','true','ENABLED','production','integration ']){
      if(value===undefined)delete process.env[key];else process.env[key]=value;
      for(const path of paths)assert.deepEqual(await body(await GET(request(path)),404),
        {detail:'Not found.'});
      process.env[key]=original;
    }
  }
  assert.equal(upstreamFetch.mock.callCount(),0);
});

test('missing product tenant/profile/origin/secret denies all Assistant GET without upstream fetch',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>upstream(access()));
  for(const field of ['CRM_WEB_PROFILE','CRM_WEB_TENANT_ID','CRM_WEB_PUBLIC_ORIGIN','CRM_WEB_PROXY_VISITOR_SECRET']){
    const original=process.env[field];
    delete process.env[field];
    assert.deepEqual(await body(await GET(request(paths[0])),404),{detail:'Not found.'});
    process.env[field]=original;
  }
  for(const v of ['','REALTY','test','production']){
    process.env.CRM_WEB_PROFILE=v;
    assert.equal((await GET(request(paths[0]))).status,404);
  }
  assert.equal(fetcher.mock.callCount(),0);
});

test('with exact flags, both profiles route only four GETs to fixed private Django, with schema projection',async t=>{
  setup(t);
  const visited=[];
  const fetcher=t.mock.method(globalThis,'fetch',async (target,options)=>{
    const url=new URL(target);
    visited.push({url,method:options.method,headers:new Headers(options.headers)});
    assert.equal(url.origin,'http://django:8000');
    assert.equal(options.method,'GET');
    assert.equal(new Headers(options.headers).get('Authorization'),'Bearer synthetic.jwt.token');
    assert.equal(new Headers(options.headers).get('Cookie'),null);
    assert.equal(new Headers(options.headers).get('x-forwarded-for'),null);
    return upstream(byPath(url.pathname+url.search));
  });
  for(const profile of ['realty','saas']){
    process.env.CRM_WEB_PROFILE=profile;
    for(let i=0;i<paths.length;i++){
      // Real Next16 strips trailing slash. The NEW narrow path canonicalizer
      // must restore it before the strict-v3 compiled policy.
      const path=paths[i].replace(/\/(\?.*)?$/,(_,suffix)=>suffix??'');
      const value=await body(await GET(request(path)));
      if(i===0)assert.deepEqual(value,{use:true,runner:'ready',engine:'claude'});
      if(i===1)assert.deepEqual(value,{threads:[{id:thread,title:'Daily briefing',
        engine:'claude',updatedAt:'2026-12-10T07:00:00+00:00',active:false}]});
      if(i===2){
        assert.equal(value.runs.length,1);
        assert.equal(value.runs[0].events.length,3);
        assert.equal(JSON.stringify(value).includes('engineSessionId'),false);
      }
      if(i===3){
        assert.equal(value.lastSeq,3);
        assert.deepEqual(value.events,eventFixtures);
      }
      assert.equal(JSON.stringify(value).includes('private'),false);
      assert.equal(JSON.stringify(value).includes('internal'),false);
    }
  }
  assert.equal(fetcher.mock.callCount(),8);
  assert.ok(visited.every(v=>v.url.pathname.startsWith('/apix/crm/tenants/'+tenant+'/projects/'+project+'/assistant/')));
});

test('private original eight GETs work and five Sales POST/PUT remain default 404 when Assistant reads are ON',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>{
    return upstream({read:true,create:false,identityChange:false,relationChange:false});
  });
  const first='/api/apix/crm/tenants/'+tenant+'/projects/'+project+'/directory-access/';
  assert.deepEqual(await body(await GET(request(first))),{
    read:true,create:false,identityChange:false,relationChange:false,
  });
  for(const path of [root+'ask/',root+'runs/'+run+'/stop/',root+'runs/'+run+'/decide/',
    root+'proposals/'+thread+'/',root+'mcp/',root+'../admin/']){
    assert.deepEqual(await body(await GET(request(path)),404),{detail:'Not found.'});
  }
  assert.deepEqual(await body(await HEAD(),404),{detail:'Not found.'});
  assert.deepEqual(await body(await OPTIONS(),404),{detail:'Not found.'});
  for(const method of ['POST','PUT']){
    const send=method==='POST'?POST:PUT;
    assert.deepEqual(await body(await send(request(paths[0],method)),404),{detail:'Not found.'});
  }
  assert.equal(fetcher.mock.callCount(),1);
});

test('unsupported method/query, foreign tenant, duplicate after, invalid ID and missing Bearer deny before Django',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>upstream(access()));
  const attempts=[
    paths[0].replace(tenant,foreign),
    paths[1].replace(project,'invalid'),
    paths[2].replace(thread,'../admin'),
    paths[1]+'?after=1',
    paths[2]+'?q=1',
    paths[3].replace('?after=0',''),
    paths[3].replace('?after=0','?after=-1'),
    paths[3].replace('?after=0','?after=01'),
    paths[3].replace('?after=0','?after=1000000000'),
    paths[3].replace('?after=0','?after=0&after=1'),
    paths[3].replace('?after=0','?admin=1'),
    paths[0].replace('/api/','/'),
  ];
  for(const path of attempts)assert.equal((await GET(request(path))).status,404,path);
  for(const headers of [{},{Cookie:'secret=1'},{Authorization:'Basic abc'},{
    Authorization:'Bearer one two'},{Authorization:'Bearer a, Bearer b'}]){
    assert.deepEqual(await body(await GET(request(paths[1],'GET',headers)),401),
      {detail:'Authentication required.'});
  }
  assert.equal(fetcher.mock.callCount(),0);
});

test('Django JWT and real assistant_use remain authoritative, not a syntactically valid Bearer',async t=>{
  setup(t);
  let status=401;
  const fetcher=t.mock.method(globalThis,'fetch',async()=>upstream({private:'internal'},status));
  for(const [code,detail] of [[401,'Authentication required.'],[403,'Assistant unavailable.'],
    [404,'Assistant unavailable.'],[500,'Assistant service unavailable.']]){
    status=code;
    assert.deepEqual(await body(await GET(request(paths[1])),code===404?403:code===500?503:code),
      {detail});
  }
  assert.equal(fetcher.mock.callCount(),4);
});

test('complete terminal Assistant event page must end with the matching native done event',()=>{
  for(const invalid of [
    {...events(),events:[...eventFixtures.slice(0,2),e(3,'text',{text:'not a done event'})]},
    {...events(),events:[...eventFixtures.slice(0,2),e(3,'done',{state:'failed'})]},
    {...events(),state:'running'},
    {...events(),lastSeq:4}, // done before high-water is not a valid native log
  ]){
    assert.equal(projectAssistantRead('events',invalid,run,0),null,JSON.stringify(invalid));
  }
  // Native read_events is bounded to 500; a prefix without the final done is
  // valid while lastSeq is larger. Never invent that terminal event.
  const prefix={...events(),lastSeq:6,events:eventFixtures.slice(0,2)};
  assert.equal(projectAssistantRead('events',prefix,run,0)?.lastSeq,6);
  assert.equal(projectAssistantRead('events',{...events(),events:eventFixtures.slice(0,2)},run,0)?.lastSeq,3,
    'an incomplete contiguous prefix must not be mistaken for a forged completed event');
  // No new rows after a previously complete cursor is a valid no-op.
  assert.deepEqual(projectAssistantRead('events',{...events(),events:[]},run,3)?.events,[]);
});

test('complete terminal Assistant thread turn refuses a missing, contradictory or premature done',()=>{
  for(const invalidRun of [
    {...threadView().runs[0],events:[...eventFixtures.slice(0,2),e(3,'text',{text:'not done'})]},
    {...threadView().runs[0],events:[...eventFixtures.slice(0,2),e(3,'done',{state:'failed'})]},
    {...threadView().runs[0],state:'running'},
    {...threadView().runs[0],lastSeq:4},
    {...threadView().runs[0],lastSeq:0,events:[]},
  ]){
    assert.equal(projectAssistantRead('thread',{...threadView(),runs:[invalidRun]},thread),null,
      JSON.stringify(invalidRun));
  }
  assert.ok(projectAssistantRead('thread',threadView(),thread));
  assert.ok(projectAssistantRead('thread',{...threadView(),runs:[
    {...threadView().runs[0],events:eventFixtures.slice(0,2)},
  ]},thread),'partial page remains readable without a synthetic done event');
  const incomplete={...threadView().runs[0],lastSeq:7,events:eventFixtures.slice(0,2)};
  assert.ok(projectAssistantRead('thread',{...threadView(),runs:[incomplete]},thread),
    'a capped prefix must remain readable without falsely claiming completion');
});

test('product read projector preserves native multiline question and exact UTF-8 16KiB boundary',()=>{
  const valid=[
    'Please read this exchange:\nFirst question\r\nSecond question\tIndented',
    '🦎'.repeat(4096),
    '', // Native approval continuation has no new question text.
  ];
  for(const question of valid){
    const raw=structuredClone(threadView());
    raw.runs[0].question=question;
    const value=projectAssistantRead('thread',raw,thread);
    assert.ok(value,JSON.stringify(question).slice(0,80));
    assert.equal(value.runs[0].question,question);
  }
  for(const question of ['🦎'.repeat(4097),'unsafe\u0000prompt','Whitespace\u007fcontrol']){
    const raw=structuredClone(threadView());
    raw.runs[0].question=question;
    assert.equal(projectAssistantRead('thread',raw,thread),null,
      'cannot accept an impossible native question by counting codepoints instead of UTF-8 bytes');
  }
});

test('extra internal tool outputs/events, impossible schema and actor/run mix refuse the entire response',async t=>{
  setup(t);
  let data=events();
  const fetcher=t.mock.method(globalThis,'fetch',async()=>upstream(data));
  for(const value of [
    {...events(),runId:foreign},
    {...events(),events:[eventFixtures[0],{...eventFixtures[1],seq:3}]},
    {...events(),events:[{seq:1,kind:'tool.raw',data:{secret:'dont leak'}}]},
    {...events(),events:[{seq:1,kind:'text',data:{text:'valid',apiKey:'DONT_LEAK'}}]},
    {...events(),events:[{seq:1,kind:'text',data:{text:'a'.repeat(100001)}}]},
    {...events(),events:[{seq:1,kind:'error',data:{code:'engine',message:'provider traceback secret'}}]},
    {...events(),events:[{seq:1,kind:'usage',data:{input_tokens:-1,output_tokens:50}}]},
  ]){
    data=value;
    assert.deepEqual(await body(await GET(request(paths[3])),503),{detail:'Assistant service unavailable.'});
  }
  assert.equal(fetcher.mock.callCount(),7);
  assert.equal(projectAssistantEvent({seq:1,kind:'done',data:{state:'answered'}})?.kind,'done');
  assert.equal(projectAssistantEvent({seq:1,kind:'tool_call',data:{secret:'system'}}),null);
});

test('upstream malformed/oversized response and invalid response caps never leak raw body',async t=>{
  setup(t);
  let result=upstream(access());
  t.mock.method(globalThis,'fetch',async()=>result);
  const malformed=[
    new Response('<script>raw secret</script>',{headers:{'content-type':'text/html'}}),
    new Response('not-json',{headers:{'content-type':'application/json'}}),
    new Response('',{headers:{'content-type':'application/json'}}),
    upstream({use:'true',runner:'ready',engine:'claude'}),
  ];
  for(let i=0;i<malformed.length;i++){
    result=malformed[i];
    const got=await GET(request(paths[0]));
    assert.equal(got.status,503,'malformed input index '+i);
    assert.equal((await got.text()).includes('secret'),false);
  }
  // The released strict proxy normalizes upstream response headers before
  // returning them. Test malformed content-length at the bounded projection's
  // OWN ingress, not after the proxy has sanitized/dropped the bad header.
  for(const badLength of ['banana','500000']){
    const direct=createAssistantReadBoundary({
      GET:async()=>upstream(access(),200,{'content-length':badLength}),
    },{profile:'realty',tenantId:tenant});
    assert.deepEqual(await body(await direct.GET(request(paths[0])),503),
      {detail:'Assistant service unavailable.'});
  }
  const downstream={GET:async()=>upstream(access())};
  assert.throws(()=>createAssistantReadBoundary(downstream,{profile:'realty',tenantId:tenant,
    limits:{...ASSISTANT_READ_LIMITS,threads:1000000}}),/cap invalid/);
  assert.throws(()=>createAssistantReadBoundary(downstream,{profile:'realty',tenantId:tenant,
    responseTimeoutMs:10000}),/cap invalid/);
});

test('source operation and handler drift never silently widen the current default-on business surface',()=>{
  const r=readFileSync(new URL('../../app/api/apix/crm/[...path]/route.ts',import.meta.url),'utf8');
  const source=readFileSync(new URL('../../app/_lib/gateway/browser-reads.ts',import.meta.url),'utf8');
  const client=readFileSync(new URL('../../app/_workspace/assistant-read-candidate.ts',import.meta.url),'utf8');
  assert.match(r,/CRM_WEB_STAGE === 'integration'/);
  assert.match(r,/CRM_WEB_ASSISTANT_HOST === 'enabled'/);
  assert.match(r,/CRM_WEB_ASSISTANT_READS === 'enabled'/);
  // Two doors and no third: the integration reads, and a production deployment's own switch (assistant-operations.mjs).
  assert.match(r,/const deployed = assistantAdmitted\(\);\s*if \(!deployed && !integrationAssistantReadsAdmitted\(\)\) return deny\(\);/);
  assert.match(r,/if \(!assistantAdmitted\(\) \|\| /);
  assert.equal(r.match(/assistantAdmitted\(\)/g).length,2);
  assert.doesNotMatch(source,/crmAssistant(Ask|Stop|Decide)|crm_assistant_(ask|stop|decide)/);
  assert.doesNotMatch(client,/djangoFetch\(|\bfetch\(|getCrmAssistantAskUrl|getCrmAssistantStopUrl/);
  assert.doesNotMatch(r,/read-only Agent Chat.*public OAuth MCP/i);
});
