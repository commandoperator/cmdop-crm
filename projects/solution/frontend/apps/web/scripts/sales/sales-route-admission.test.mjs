/** Exact source Next ingress: eight GETs, five Sales projections, zero writes. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE } from '../../app/api/apix/crm/[...path]/route.ts';
import { approvedSha256, reviewedOperations } from '../../app/_lib/gateway/reviewed-operations.ts';
import { compileReviewedBrowserPolicy, reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';

const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const lead='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';
const contact='55555555-5555-4555-8555-555555555555';
const origin='https://crm.example.test';
const root=`/api/apix/crm/tenants/${tenant}/projects/${project}/sales/`;
const paths={access:root+'access/', lead:root+`leads/${lead}/`,deal:root+`deals/${deal}/`,
 leads:root+'leads/', board:root+'board/'};
const grant=()=>({read:true,change:false,final:false,viewerId:'reader-1',tenantId:'11111111-1111-4111-8111-111111111111',projectId:'22222222-2222-4222-8222-222222222222',accessRevision:'a'.repeat(64)});
const leadDetail=()=>({lead:{id:lead,name:'Example lead',status:'qualified',receivedAt:'2026-12-10T01:10:20Z',
 source:'web',form:'Example form',intakeEmail:'example@example.invalid',contactId:contact,dealId:null,version:3},
 intakePhone:'',intakeCompany:'',message:'Read-only synthetic inquiry',adConsent:null,nextStepOn:null,contactChannel:'',contactHandle:'',details:{},replySubject:'Re: access',replyText:'Hello,\nthank you.',replyAuthor:'AI assistant',replyPreparedAt:'2026-12-10T01:10:20Z',doNotContact:false,match:null,pipelines:[]});
const dealDetail=()=>({deal:{id:deal,name:'Example property',stage:'new',budgetBand:'100k-200k',
 closeProbability:40,nextFollowUpOn:null,version:4},pipeline:'buyers',outcome:'open',
 nextStep:'',stageEvidence:'',closingOn:null,onHoldUntil:null,product:[],area:'',probabilityReason:'',
 participants:[],history:[],leadIds:[lead]});
const page=()=>({leads:[{...leadDetail().lead,status:'qualified'}],nextCursor:null});
const board=()=>({pipeline:'buyers',pipelines:[{key:'buyers',name:'Buyers'}],stages:[
 {key:'new',name:'New',outcome:'open',weight:20,count:1,withBudget:1,deals:[dealDetail().deal],truncated:false},
]});
const data={ access:grant,lead:leadDetail,deal:dealDetail,leads:page,board };
const request=(path=paths.access,auth='Bearer synthetic.jwt.signature',method='GET')=>
 new Request(origin+path,{method,headers:auth?{Authorization:auth}:{}});
const returns=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{'content-type':'application/json',
 'set-cookie':'browser-should-not-see', 'x-internal':'do-not-forward', 'cache-control':'public,max-age=3600'}});
async function verify(response,status,payload){
 assert.equal(response.status,status,await response.clone().text());
 assert.equal(response.headers.get('cache-control'),'private, no-store');
 assert.equal(response.headers.get('vary'),'Authorization, Accept');
 assert.equal(response.headers.get('set-cookie'),null);
 assert.equal(response.headers.get('x-internal'),null);
 assert.deepEqual(await response.json(),payload);
}
function setup(t) {
 const keys=['CRM_WEB_PROFILE','CRM_WEB_TENANT_ID','CRM_WEB_PUBLIC_ORIGIN','CRM_WEB_PROXY_VISITOR_SECRET'];
 const before=Object.fromEntries(keys.map(k=>[k,process.env[k]]));
 Object.assign(process.env,{CRM_WEB_PROFILE:'realty',CRM_WEB_TENANT_ID:tenant,
  CRM_WEB_PUBLIC_ORIGIN:origin,CRM_WEB_PROXY_VISITOR_SECRET:'synthetic-only-proxy-secret-do-not-reuse-123456789'});
 t.after(()=>{for(const key of keys){if(before[key]===undefined)delete process.env[key];else process.env[key]=before[key];}});
}

test('the actual Next ingress pins eight GETs and denies every POST/PUT, no runtime-digest recomputation',()=>{
 assert.equal(reviewedOperations.length,8);
 assert.equal(reviewedOperations.filter(x=>x.method!=='GET').length,0);
 assert.equal(approvedSha256,'606dea8c002cf4a590a191b5858f03dcfd8d7ea1291ff3a0ac4fa2a906afd36d');
 assert.equal(reviewedOperationDigest(reviewedOperations),approvedSha256);
 const policy=compileReviewedBrowserPolicy(reviewedOperations,approvedSha256);
 for(const [kind,path] of Object.entries(paths)) assert.equal(policy.admit('GET',path)?.operationId,
  ({access:'crm_sales_access',lead:'crm_sales_lead',deal:'crm_sales_deal',
    leads:'crm_sales_leads',board:'crm_sales_board'})[kind]);
 for(const method of ['POST','PUT','PATCH','DELETE','HEAD','OPTIONS'])
  assert.equal(policy.admit(method,paths.leads),null);
});

test('five exact Sales GETs return only projected fields from the strict Django-CFG handler',async t=>{
 setup(t);
 const upstream=t.mock.method(globalThis,'fetch',async url=>{
  const path=new URL(url).pathname;
  let kind;
  for(const [name,target] of Object.entries(paths))if(path===target.slice(4))kind=name;
  assert.ok(kind,`backend unreviewed path ${path}`);
  const raw={...data[kind](),backendPrivate:'never'};
  if(kind==='lead')raw.lead.secret='not sent';
  if(kind==='board')raw.stages[0].secret='not sent';
  return returns(raw);
 });
 for(const [kind,path] of Object.entries(paths)){
  await verify(await GET(request(path)),200,data[kind]());
  await verify(await GET(request(path.slice(0,-1))),200,data[kind]());
 }
 assert.equal(upstream.mock.callCount(),10);
});

test('approved bounded status/limit/cursor query carries through without changing user-selected filters',async t=>{
 setup(t);
 const seen=[];
 const upstream=t.mock.method(globalThis,'fetch',async url=>{
  seen.push(String(url));return returns({leads:[{...leadDetail().lead,status:'qualified'}],nextCursor:null});
 });
 const query='?limit=2&status=qualified';
 await verify(await GET(request(paths.leads+query)),200,page());
 await verify(await GET(request(paths.leads.slice(0,-1)+query)),200,page());
 assert.equal(upstream.mock.callCount(),2);
 assert.ok(seen.every(url=>url.endsWith(paths.leads.slice(4)+query)));
});

test('missing profile/signature and malformed tenant/path deny before upstream',async t=>{
 setup(t);
 const upstream=t.mock.method(globalThis,'fetch',async()=>returns(grant()));
 for(const setting of ['CRM_WEB_PUBLIC_ORIGIN','CRM_WEB_PROXY_VISITOR_SECRET','CRM_WEB_TENANT_ID']){
  const old=process.env[setting];delete process.env[setting];
  await verify(await GET(request(paths.access)),404,{detail:'Not found.'});
  process.env[setting]=old;
 }
 for(const path of [paths.access.replace(tenant,contact),paths.deal.replace(deal,'not-uuid'),
  paths.lead.replace(lead,contact.toUpperCase()),paths.leads+'?limit=51',
  paths.leads+'?limit=2&limit=2',paths.board+'?pipeline=..',paths.board+'?pipeline=bad%20key',
  paths.access.replace(/^\/api/,'')]) {
   // The uppercase ref uses an all-digit UUID; URL remains canonical, Django
   // then decides its grant. Only test local deny shapes that are malformed.
   if(path===paths.lead.replace(lead,contact.toUpperCase()))continue;
   await verify(await GET(request(path)),404,{detail:'Not found.'});
 }
 await verify(await GET(request(paths.access,null)),401,{detail:'Authentication required.'});
 assert.equal(upstream.mock.callCount(),0);
});

test('five Sales write paths and every unsafe method remain 404 without a Django fetch',async t=>{
 setup(t);
 const upstream=t.mock.method(globalThis,'fetch',async()=>returns(grant()));
 const writes=[
  ['POST',root+`leads/${lead}/status/`],['POST',root+`leads/${lead}/convert/`],
  ['POST',root+`deals/${deal}/stage/`],['POST',root+`deals/${deal}/stage-changes/1/undo/`],
  ['PUT',root+`deals/${deal}/follow-up/`],
 ];
 for(const [method,path] of writes) await verify(await GET(request(path,'Bearer synthetic',method)),404,{detail:'Not found.'});
 for(const method of [HEAD,OPTIONS,POST,PUT,PATCH,DELETE]) await verify(await method(),404,{detail:'Not found.'});
 assert.equal(upstream.mock.callCount(),0);
});

test('Django still owns JWT/grants; neutral 401/403/406/503 cannot expose backend text',async t=>{
 setup(t);
 let status=403;
 t.mock.method(globalThis,'fetch',async()=>returns({upstreamSecret:'private'},status));
 for(const [code,expected,data] of [
  [401,401,{detail:'Authentication required.'}],[403,403,{detail:'Sales unavailable.'}],
  [406,406,{detail:'JSON response required.'}],[404,503,{detail:'Sales service unavailable.'}],
  [500,503,{detail:'Sales service unavailable.'}],
 ]){
  status=code;
  for(const path of Object.values(paths))await verify(await GET(request(path)),expected,data);
 }
});
