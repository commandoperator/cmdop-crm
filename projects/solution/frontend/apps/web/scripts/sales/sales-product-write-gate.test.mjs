/** Actual PRODUCT Next route, nonproduction triple-gated, no UI sends. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { POST, PUT, GET, HEAD, OPTIONS } from '../../app/api/apix/crm/[...path]/route.ts';
import { reviewedOperations, approvedSha256 } from '../../app/_lib/gateway/reviewed-operations.ts';
import {
  sourceOnlyThirteenOperations, approvedS2b2aSha256, proposedS2b1aSha256,
} from '../../app/_lib/gateway/sales-write-reviewed-candidate.mjs';
import { reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const lead='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';
const contact='55555555-5555-4555-8555-555555555555';
const command='66666666-6666-4666-8666-666666666666';
const origin='https://crm.example.test';
const root='/api/apix/crm/tenants/'+tenant+'/projects/'+project+'/sales/';
const key=['CRM_WEB_PROFILE','CRM_WEB_TENANT_ID','CRM_WEB_PUBLIC_ORIGIN','CRM_WEB_PROXY_VISITOR_SECRET',
  'CRM_WEB_STAGE','CRM_WEB_SALES_HOST','CRM_WEB_SALES_MUTATIONS'];
const config=()=>({
  CRM_WEB_PROFILE:'realty',CRM_WEB_TENANT_ID:tenant,
  CRM_WEB_PUBLIC_ORIGIN:origin,
  CRM_WEB_PROXY_VISITOR_SECRET:'fixture-only-token-never-use-production-0123456789',
  CRM_WEB_STAGE:'integration',CRM_WEB_SALES_HOST:'enabled',
  CRM_WEB_SALES_MUTATIONS:'enabled',
});
function setup(t,options=config()){
  const before=Object.fromEntries(key.map(k=>[k,process.env[k]]));
  for(const k of key)delete process.env[k];
  Object.assign(process.env,options);
  t.after(()=>{
    for(const k of key){
      if(before[k]===undefined)delete process.env[k];
      else process.env[k]=before[k];
    }
  });
}
const cmds=[
  ['POST','leads/'+lead+'/status/',
    {commandId:command,expectedVersion:7,status:'qualified'},lead],
  ['POST','leads/'+lead+'/convert/',
    {commandId:command,expectedVersion:7,contactId:contact,pipeline:'buyers',evidence:'Human review'},lead],
  ['POST','deals/'+deal+'/stage/',
    {commandId:command,expectedVersion:7,confirmFinal:false,evidence:'Human review',stage:'viewing'},deal],
  ['POST','deals/'+deal+'/stage-changes/17/undo/',
    {commandId:command,expectedVersion:7,evidence:'Reviewed undo'},deal],
  ['PUT','deals/'+deal+'/follow-up/',
    {commandId:command,expectedVersion:7,on:'2026-12-15'},deal],
];
function make(method,path,body,headers={}){
  return new Request(origin+path,{
    method,headers:{
      Origin:origin,Authorization:'Bearer synthetic.jwt.token',
      'Content-Type':'application/json',Accept:'application/json',
      ...headers,
    },body:JSON.stringify(body),
  });
}
const action=(entry,path=entry[1])=>make(entry[0],root+path,entry[2]);
const responseFor=(entry)=>{
  const [,method,,id]=entry;
  return id===lead?{id,status:entry===cmds[1]?'converted':'qualified',version:8,dealId:entry===cmds[1]?deal:null}
    :{id,name:'Synthetic deal',pipeline:'buyers',stage:'viewing',outcome:'open',
      version:8,nextFollowUpOn:'2026-12-15'};
};
const upstream=(body,status=200)=>new Response(JSON.stringify(body),{
  status,headers:{'content-type':'application/json','cache-control':'public,max-age=900',
    'set-cookie':'must-not-forward','x-internal-only':'never'},
});
async function verify(reply,status,body){
  assert.equal(reply.status,status,await reply.clone().text());
  assert.equal(reply.headers.get('cache-control'),'private, no-store');
  assert.equal(reply.headers.get('set-cookie'),null);
  assert.equal(reply.headers.get('x-internal-only'),null);
  assert.deepEqual(await reply.json(),body);
}
const serve=(entry)=>entry[0]==='POST'?POST(action(entry)):PUT(action(entry));

test('two independently pinned manifests stay static and the default product route is physically one',()=>{
  assert.equal(reviewedOperations.length,8);
  assert.ok(reviewedOperations.every(op=>op.method==='GET'));
  assert.equal(reviewedOperationDigest(reviewedOperations),approvedSha256);
  assert.equal(approvedSha256,'606dea8c002cf4a590a191b5858f03dcfd8d7ea1291ff3a0ac4fa2a906afd36d');
  assert.equal(sourceOnlyThirteenOperations.length,13);
  assert.equal(approvedS2b2aSha256,proposedS2b1aSha256);
  assert.equal(approvedS2b2aSha256,'05090b53dc2a9456393dbdbe2982da0f8318b7e6b45d0cf7780ed70bdabf8c80');
  assert.equal(reviewedOperationDigest(sourceOnlyThirteenOperations),approvedS2b2aSha256);
  const src=readFileSync(new URL('../../app/api/apix/crm/[...path]/route.ts',import.meta.url),'utf8');
  assert.match(src,/createApiProxyRoute/);
  assert.match(src,/createSourceOnlySalesWriteBoundary/);
  assert.match(src,/export async function POST\(request: Request\)/);
  assert.match(src,/export async function PUT\(request: Request\)/);
  assert.match(src,/CRM_WEB_STAGE === 'integration'/);
  assert.match(src,/CRM_WEB_SALES_HOST === 'enabled'/);
  assert.match(src,/CRM_WEB_SALES_MUTATIONS === 'enabled'/);
  const ui=readFileSync(new URL('../../app/_workspace/sales.tsx',import.meta.url),'utf8');
  // A stage choice may open a source-backed *read-only* Review, never submit.
  assert.match(ui,/onMove=\{previewAllowed/);
  assert.match(ui,/prepareReadOnlyStageReview/);
  assert.doesNotMatch(ui,/onStatus=|onUndo=|onCommand=|onRequestSubmit\s*=|createSourceOnlySalesReviewAttempt|djangoFetch\(/);
});

test('absent any one of three independent flags or any lookalike leaves every five mutation 404',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>upstream({unexpected:'must never reach'}));
  const three=['CRM_WEB_STAGE','CRM_WEB_SALES_HOST','CRM_WEB_SALES_MUTATIONS'];
  for(const gate of three){
    for(const bad of [undefined,'','true','1','ENABLED',gate==='CRM_WEB_STAGE'?'production':'enabled ']){
      const before=process.env[gate];
      if(bad===undefined)delete process.env[gate];else process.env[gate]=bad;
      for(const entry of cmds)await verify(await serve(entry),404,{detail:'Not found.'});
      process.env[gate]=before;
    }
  }
  assert.equal(fetcher.mock.callCount(),0);
});

test('missing signing/configuration and unsupported profile fails closed before any Django call',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>upstream({unexpected:'must never reach'}));
  for(const k of ['CRM_WEB_PROFILE','CRM_WEB_TENANT_ID','CRM_WEB_PUBLIC_ORIGIN','CRM_WEB_PROXY_VISITOR_SECRET']){
    const prior=process.env[k];delete process.env[k];
    await verify(await POST(action(cmds[0])),404,{detail:'Not found.'});
    process.env[k]=prior;
  }
  for(const value of ['','test','production','REALTY']){
    process.env.CRM_WEB_PROFILE=value;
    await verify(await POST(action(cmds[0])),404,{detail:'Not found.'});
  }
  assert.equal(fetcher.mock.callCount(),0);
});

test('when ALL integration gates are present the SAME product route dispatches exactly five bounded commands',async t=>{
  setup(t);
  const seen=[];
  const fetcher=t.mock.method(globalThis,'fetch',async (target,opts)=>{
    const url=new URL(target);
    seen.push({url:url.pathname,method:opts.method,payload:JSON.parse(opts.body.toString()),headers:opts.headers});
    const entry=cmds.find(x=>url.pathname===root.slice(4)+x[1]);
    assert.ok(entry,'only exact five reviewed operation shapes');
    assert.equal(url.origin,'http://django:8000');
    assert.equal(opts.headers.get('Authorization'),'Bearer synthetic.jwt.token');
    assert.equal(opts.headers.get('Cookie'),null);
    assert.equal(opts.headers.get('Origin'),null,'Next proxy validates Origin but does not send an inferred one');
    return upstream({...responseFor(entry),privateBackendValue:'never leaked'});
  });
  for(const entry of cmds){
    const reply=await serve(entry);
    assert.equal(reply.status,200,entry[1]+' '+await reply.clone().text());
    await verify(reply,200,responseFor(entry));
  }
  assert.equal(fetcher.mock.callCount(),5);
  assert.deepEqual(seen.map(x=>x.url),cmds.map(x=>root.slice(4)+x[1]));
  assert.deepEqual(seen.map(x=>x.method),['POST','POST','POST','POST','PUT']);
  assert.deepEqual(seen.map(x=>x.payload.expectedVersion),[7,7,7,7,7]);
});

test('real default-off GET policy unchanged even while command gate is on',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>{
    return upstream({read:true,change:false,final:false,viewerId:'reader-1',tenantId:'11111111-1111-4111-8111-111111111111',projectId:'22222222-2222-4222-8222-222222222222',accessRevision:'a'.repeat(64)});
  });
  const req=new Request(origin+root+'access/',{headers:{Authorization:'Bearer fixture',
    Accept:'application/json'}});
  await verify(await GET(req),200,{read:true,change:false,final:false,viewerId:'reader-1',tenantId:'11111111-1111-4111-8111-111111111111',projectId:'22222222-2222-4222-8222-222222222222',accessRevision:'a'.repeat(64)});
  assert.equal(fetcher.mock.callCount(),1);
  await verify(await GET(new Request(origin+root+'leads/'+lead+'/status/')),404,{detail:'Not found.'});
  assert.equal(fetcher.mock.callCount(),1);
});

test('Origin, content body, final-stage confirmation, status code and method stay fail-closed',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>upstream({id:lead,version:8,status:'qualified',dealId:null}));
  await verify(await POST(make('POST',root+cmds[0][1],cmds[0][2],{Origin:''})),403,{detail:'Forbidden.'});
  await verify(await POST(make('POST',root+cmds[0][1],cmds[0][2],{Origin:'https://foreign.invalid'})),
    403,{detail:'Forbidden.'});
  await verify(await POST(make('POST',root+cmds[0][1],cmds[0][2],{Authorization:''})),
    401,{detail:'Authentication required.'});
  await verify(await POST(make('POST',root+cmds[0][1],cmds[0][2],{Accept:'text/html'})),
    406,{detail:'JSON response required.'});
  await verify(await POST(make('POST',root+cmds[0][1],{...cmds[0][2],extra:true})),
    400,{detail:'Invalid command.'});
  await verify(await POST(make('POST',root+cmds[2][1],{...cmds[2][2],confirmFinal:true})),
    400,{detail:'Invalid command.'});
  await verify(await POST(make('POST',root+cmds[0][1]+'?overpost=1',cmds[0][2])),
    404,{detail:'Not found.'});
  await verify(await POST(make('POST',root.replace(tenant,contact)+cmds[0][1],cmds[0][2])),
    404,{detail:'Not found.'});
  await verify(await POST(make('POST',root+cmds[3][1].replace('/17/','/017/'),cmds[3][2])),
    404,{detail:'Not found.'});
  await verify(await POST(make('POST',root+cmds[4][1],cmds[4][2])),404,{detail:'Not found.'});
  await verify(await HEAD(),404,{detail:'Not found.'});
  await verify(await OPTIONS(),404,{detail:'Not found.'});
  assert.equal(fetcher.mock.callCount(),0);
});

test('Django 409 is not retried; private error body is withheld by source projector',async t=>{
  setup(t);
  const fetcher=t.mock.method(globalThis,'fetch',async()=>{
    return upstream({detail:'private tenant existence or source'},409);
  });
  await verify(await serve(cmds[0]),409,{detail:'Record changed; refresh before editing.'});
  assert.equal(fetcher.mock.callCount(),1);
});
