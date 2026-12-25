/** Exact-source proof, no Next write route imported or enabled. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import {
  createApiProxyRoute, compileReviewedBrowserPolicy, reviewedOperationDigest,
} from '@djangocfg/nextjs/api-proxy';
import { approvedSha256, reviewedOperations } from '../../app/_lib/gateway/reviewed-operations.ts';
import {
  proposedS2b1aSha256, sourceOnlySalesWriteOperations, sourceOnlyThirteenOperations,
} from '../../app/_lib/gateway/sales-write-reviewed-candidate.mjs';
import { createSourceOnlySalesWriteBoundary } from '../../app/_lib/gateway/sales-write-boundary.mjs';
import { projectSalesWriteBody } from '../../app/_lib/gateway/sales-write-contract.mjs';
import { auditSalesWriteFiles } from './verify-sales-writes.mjs';

const tenant='11111111-1111-4111-8111-111111111111';
const foreignTenant='99999999-9999-4999-8999-999999999999';
const project='22222222-2222-4222-8222-222222222222';
const lead='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';
const contact='55555555-5555-4555-8555-555555555555';
const command='66666666-6666-4666-8666-666666666666';
const origin='https://crm.example.test';
const root='/api/apix/crm/tenants/'+tenant+'/projects/'+project+'/sales/';
const commands=[
  ['crm_sales_lead_status','POST','leads/'+lead+'/status/',
    {commandId:command,expectedVersion:7,status:'qualified'},lead],
  ['crm_sales_lead_convert','POST','leads/'+lead+'/convert/',
    {commandId:command,expectedVersion:7,contactId:contact,pipeline:'buyers',evidence:'Current review'},lead],
  ['crm_sales_deal_stage','POST','deals/'+deal+'/stage/',
    {commandId:command,expectedVersion:7,evidence:'Human reviewed action',stage:'working',confirmFinal:false},deal],
  ['crm_sales_deal_stage_undo','POST','deals/'+deal+'/stage-changes/17/undo/',
    {commandId:command,expectedVersion:7,evidence:'Human undo evidence',confirmFinal:false},deal],
  ['crm_sales_deal_follow_up','PUT','deals/'+deal+'/follow-up/',
    {commandId:command,expectedVersion:7,on:'2026-12-15'},deal],
];
const initialStatus=()=>({id:lead,status:'qualified',version:8,dealId:null});
const resultFor=(id,op)=>id===lead
  ?{...initialStatus(),status:op==='crm_sales_lead_convert'?'converted':'qualified',
    dealId:op==='crm_sales_lead_convert'?deal:null}
  :{id:deal,name:'Current synthetic deal',pipeline:'buyers',
    stage:'working',outcome:'open',version:8,nextFollowUpOn:'2026-12-15'};
const reply=(body,status=200,extra={})=>new Response(JSON.stringify(body),{
  status,headers:{'content-type':'application/json','cache-control':'public,max-age=900',
    'set-cookie':'must-not-reach-client','x-private-token':'must-not-reach-client',...extra},
});
const validBody=(op,body)=>JSON.stringify(projectSalesWriteBody(op,body));
const call=(entry,changes={})=>{
  const [op,method,path,body]=entry;
  const headers={
    Origin:origin,Accept:'application/json',Authorization:'Bearer synthetic.jwt.signature',
    'Content-Type':'application/json','Cookie':'browser=true','X-Untrusted':'ignore-this',
    ...(changes.headers??{}),
  };
  const raw=changes.raw??validBody(op,body);
  return new Request(origin+(changes.path??root+path),{
    method:changes.method??method,headers,body:raw,
  });
};
function setup(t,config={}){
  const strict=createApiProxyRoute({
    internalOrigin:'http://django:8000',publicOrigin:origin,
    reviewed:{operations:sourceOnlyThirteenOperations,approvedSha256:proposedS2b1aSha256},
    maxBody:12288,timeoutMs:5000,
    visitorHeader:{secret:'synthetic-signature-key-for-review-only-1234567',resolve:()=>null},
  });
  const bound=createSourceOnlySalesWriteBoundary(strict,{
    tenantId:tenant,profile:'realty',publicOrigin:origin,...config,
  });
  const seen=[];
  const upstream=t.mock.method(globalThis,'fetch',async (url,options)=>{
    const uri=new URL(url);
    seen.push({path:uri.pathname,method:options.method,headers:options.headers,
      payload:JSON.parse(options.body.toString())});
    assert.equal(uri.origin,'http://django:8000');
    assert.equal(options.headers.get('Cookie'),null);
    assert.equal(options.headers.get('X-Untrusted'),null);
    assert.equal(options.headers.get('Authorization'),'Bearer synthetic.jwt.signature');
    assert.equal(options.headers.get('Content-Type'),'application/json');
    const commandEntry=commands.find(([,,p])=>uri.pathname===root.slice(4)+p);
    assert.ok(commandEntry,'exact Django path only');
    return reply({ ...resultFor(commandEntry[4],commandEntry[0]), backendPrivate:'never-leak' });
  });
  return {bound,seen,upstream};
}
const safe=async(response,status,body)=>{
  assert.equal(response.status,status,await response.clone().text());
  assert.deepEqual(await response.json(),body);
  assert.equal(response.headers.get('Cache-Control'),'private, no-store');
  assert.equal(response.headers.get('Vary'),'Authorization, Origin, Accept');
  assert.equal(response.headers.get('Set-Cookie'),null);
  assert.equal(response.headers.get('X-Private-Token'),null);
};

test('five write candidates exactly match the current generated Django schema and same strict thirteen-operation compiler',()=>{
  const qualified=auditSalesWriteFiles();
  assert.equal(qualified.operations.length,5);
  assert.equal(qualified.status,'SOURCE_ONLY');
  assert.equal(qualified.specSha256,'370cb8a1961e4582c2140d5a06c5e1d9f3243ed33e50ddec5231f65f94f549f7');
  assert.equal(sourceOnlyThirteenOperations.length,13);
  assert.equal(reviewedOperations.length,8);
  assert.ok(reviewedOperations.every(op=>op.method==='GET'));
  assert.equal(approvedSha256,'606dea8c002cf4a590a191b5858f03dcfd8d7ea1291ff3a0ac4fa2a906afd36d');
  assert.equal(reviewedOperationDigest(reviewedOperations),approvedSha256);
  assert.equal(sourceOnlySalesWriteOperations.length,5);
  assert.equal(reviewedOperationDigest(sourceOnlyThirteenOperations),proposedS2b1aSha256);
  const policy=compileReviewedBrowserPolicy(sourceOnlyThirteenOperations,proposedS2b1aSha256);
  for(const [op,method,path] of commands){
    assert.equal(policy.admit(method,root+path)?.operationId,op);
    assert.equal(policy.admit(method==='POST'?'PUT':'POST',root+path),null);
    assert.equal(policy.admit(method,root+path+'?view=all'),null);
    assert.equal(policy.admit(method,root+path.slice(0,-1)),null);
  }
  assert.equal(policy.admit('POST',root+'deals/'+deal+'/stage-changes/0/undo/'),null);
  assert.equal(policy.admit('POST',root+'deals/'+deal+'/stage-changes/017/undo/'),null);
  assert.equal(policy.admit('POST',root+'deals/'+deal+'/stage-changes/2147483648/undo/'),null);
  assert.throws(()=>compileReviewedBrowserPolicy(sourceOnlyThirteenOperations,approvedSha256),TypeError);
  assert.throws(()=>compileReviewedBrowserPolicy([
    ...reviewedOperations,...sourceOnlySalesWriteOperations.map(x=>x.operationId==='crm_sales_lead_status'?{...x,path:x.path+'unsafe/'}:x),
  ],proposedS2b1aSha256),TypeError);
  const deployed=readFileSync(new URL('../../app/api/apix/crm/[...path]/route.ts',import.meta.url),'utf8');
  assert.match(deployed,/export async function POST\(request: Request\)/);
  assert.match(deployed,/export async function PUT\(request: Request\)/);
  assert.match(deployed,/CRM_WEB_STAGE === 'integration'/);
  assert.match(deployed,/CRM_WEB_SALES_HOST === 'enabled'/);
  assert.match(deployed,/CRM_WEB_SALES_MUTATIONS === 'enabled'/);
  // Product may import the candidate only behind these independent gates.
  assert.doesNotMatch(deployed,/proposedS2b1aSha256/);
});

test('official strict proxy and bounded source-only boundary accept only five exact commands and redact result data',async t=>{
  const {bound,seen,upstream}=setup(t);
  for(const entry of commands){
    const [op,method,path,body,id]=entry;
    const response=await bound[method](call(entry));
    await safe(response,200,resultFor(id,op));
  }
  assert.equal(upstream.mock.callCount(),5);
  assert.deepEqual(seen.map(x=>x.method),['POST','POST','POST','POST','PUT']);
  assert.deepEqual(seen.map(x=>x.path),commands.map(x=>root.slice(4)+x[2]));
  for(let i=0;i<commands.length;i++){
    assert.deepEqual(seen[i].payload,projectSalesWriteBody(commands[i][0],commands[i][3]));
  }
});

test('Next terminal-slash normalization is restored only for exact reviewed commands',async t=>{
  const {bound,seen}=setup(t);
  const first=commands[0];
  await safe(await bound.POST(call(first,{path:root+first[2].slice(0,-1)})),200,resultFor(lead,first[0]));
  assert.equal(seen.length,1);
  for(const path of [root+'leads/'+lead+'/status//',root+'leads/'+lead+'/STATUS',
    root+'deals/'+deal+'/stage-changes/-1/undo/',root+'deals/'+deal+'/stage-changes/01/undo/',
    root+'deals/'+deal+'/stage-changes/2147483648/undo/',root+'deals/'+deal+'/bogus/',
    root+'leads/'+lead+'/status/%2f',root+'leads/'+lead+'/status/?debug=1',
    root.replace(tenant,foreignTenant)+first[2]]){
    await safe(await bound.POST(call(first,{path})),404,{detail:'Not found.'});
  }
  assert.equal(seen.length,1);
});

test('missing/foreign Origin, absent/ill-formed Bearer and unapproved media type do not reach Django',async t=>{
  const {bound,upstream}=setup(t);
  const entry=commands[0];
  for(const badOrigin of ['', 'https://evil.example','null','http://crm.example.test',
    'https://crm.example.test.evil.example','https://crm.example.test/']){
    const request=call(entry,{headers:{Origin:badOrigin}});
    await safe(await bound.POST(request),403,{detail:'Forbidden.'});
  }
  for(const authorization of ['','Token abc','Bearer','Bearer two parts','Bearer a,b']){
    await safe(await bound.POST(call(entry,{headers:{Authorization:authorization}})),401,
      {detail:'Authentication required.'});
  }
  for(const accept of ['text/html','application/json-evil','application/json;q=0']){
    await safe(await bound.POST(call(entry,{headers:{Accept:accept}})),406,
      {detail:'JSON response required.'});
  }
  await safe(await bound.POST(call(entry,{headers:{'Content-Type':'text/plain'}})),415,
    {detail:'JSON body required.'});
  assert.equal(upstream.mock.callCount(),0);
});

test('strict canonical JSON blocks duplicate keys, unknown fields, forged final-stage flag, wrong versions and oversized payloads',async t=>{
  const {bound,upstream}=setup(t);
  const entry=commands[0], body=entry[3];
  for(const raw of [
    '{}','null','[]','{"status":"qualified"}',
    JSON.stringify({...body,admin:true}),
    JSON.stringify({...body,expectedVersion:'7'}),
    JSON.stringify({...body,status:'converted'}),
    JSON.stringify({...body,status:'qualified'})+'\n',
    JSON.stringify({...body}).replace('"status":"qualified"',
      '"status":"qualified","status":"spam"'),
    JSON.stringify({...body}).replace('"expectedVersion":7','"expectedVersion":7.0'),
    ' '.repeat(12500),
    '{"commandId":"'+command+'","expectedVersion":7,"status":"qualified", "extra":true}',
  ]){
    await safe(await bound.POST(call(entry,{raw})),400,{detail:'Invalid command.'});
  }
  const stage=commands[2];
  await safe(await bound.POST(call(stage,{raw:JSON.stringify({...stage[3],confirmFinal:true})})),
    400,{detail:'Invalid command.'});
  const wrongMethod=call(commands[4],{method:'POST'});
  await safe(await bound.POST(wrongMethod),404,{detail:'Not found.'});
  assert.equal(upstream.mock.callCount(),0);
});

test('actual strict upstream propagates only neutral 400/401/403/409/503 without retry or private headers',async t=>{
  const {bound,upstream}=setup(t);
  for(const [code,payload] of [
    [400,{detail:'Invalid command.'}],[401,{detail:'Authentication required.'}],
    [403,{detail:'Sales unavailable.'}],[409,{detail:'Record changed; refresh before editing.'}],
    [502,{detail:'Sales service unavailable.'}],
  ]){
    upstream.mock.mockImplementation(async()=>reply({detail:'private tenant existence and user details'},code));
    await safe(await bound.POST(call(commands[0])),code===502?503:code,payload);
  }
  assert.equal(upstream.mock.callCount(),5);
});

test('200 with wrong record, version, bad Content-Type, oversize response or schema drift is UNAVAILABLE',async t=>{
  const {bound,upstream}=setup(t);
  const entry=commands[0];
  for(const response of [
    reply({...initialStatus(),id:deal}),
    reply({...initialStatus(),version:7}),
    reply({...initialStatus(),version:9}),
    reply({...initialStatus(),status:'unreviewed'}),
    reply({...initialStatus(),privateInfo:'x'.repeat(5000)}),
    reply(initialStatus(),200,{'content-type':'text/html'}),
  ]){
    upstream.mock.mockImplementationOnce(async()=>response);
    await safe(await bound.POST(call(entry)),503,{detail:'Sales service unavailable.'});
  }
  assert.equal(upstream.mock.callCount(),6);
});

test('not found, upstream failures and aborted operations never invent a successful write or retry',async t=>{
  const {bound,upstream}=setup(t);
  const entry=commands[0];
  upstream.mock.mockImplementationOnce(async()=>{throw new Error('lost response after server commit');});
  await safe(await bound.POST(call(entry)),503,{detail:'Sales service unavailable.'});
  upstream.mock.mockImplementationOnce(async()=>reply({unknown:true},404));
  await safe(await bound.POST(call(entry)),503,{detail:'Sales service unavailable.'});
  assert.equal(upstream.mock.callCount(),2);
});

test('config caps cannot be expanded and incorrect tenant/profile/public-origin are rejected',async()=>{
  const handler={POST:async()=>reply({}),PUT:async()=>reply({})};
  for(const options of [
    {tenantId:foreignTenant,profile:'unknown',publicOrigin:origin},
    {tenantId:'invalid',profile:'realty',publicOrigin:origin},
    {tenantId:tenant,profile:'realty',publicOrigin:'https://crm.example.test/'},
    {tenantId:tenant,profile:'realty',publicOrigin:origin,requestBytes:12289},
    {tenantId:tenant,profile:'realty',publicOrigin:origin,responseBytes:4097},
    {tenantId:tenant,profile:'realty',publicOrigin:origin,timeoutMs:6000},
  ])assert.throws(()=>createSourceOnlySalesWriteBoundary(handler,options),TypeError);
  assert.throws(()=>createSourceOnlySalesWriteBoundary(null,{tenantId:tenant,profile:'realty',publicOrigin:origin}),TypeError);
});
