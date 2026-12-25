import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { reviewedOperationDigest,compileReviewedBrowserPolicy } from '@djangocfg/nextjs/api-proxy';
import { auditSalesWriteFiles, qualifySalesWrites } from './verify-sales-writes.mjs';

const read=p=>JSON.parse(readFileSync(new URL(p,import.meta.url),'utf8'));
const source=read('../../app/_lib/api/generated/openapi.json');
const proposal=read('./sales-write-candidates.json');
const readCandidate=read('./sales-read-candidates.json');
const lists=read('./sales-list-candidates.json');
const clone=x=>structuredClone(x);
const rejected=(spec,proposal,re)=>assert.throws(()=>qualifySalesWrites(spec,proposal,readCandidate,lists),re);
const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const lead='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';
const prefix=`/api/apix/crm/tenants/${tenant}/projects/${project}/sales/`;

test('only the five versioned sources match full frozen Sales inventory; no runtime grant',()=>{
 const {operations,specSha256,status}=auditSalesWriteFiles();
 assert.equal(status,'SOURCE_ONLY');
 assert.equal(specSha256,'69965c1dcb8915986ccc8c7541c137f2db8a16b2da62b2c65a8c3a6312053943');
 assert.deepEqual(operations.map(x=>x.operationId),proposal.operations.map(x=>x.operationId));
 assert.deepEqual(operations.map(x=>x.method),['POST','POST','POST','POST','PUT']);
 assert.ok(operations.every(x=>x.responseSchema==='LeadState'||x.responseSchema==='DealState'));
});

test('test-only exact official framework compiler checks methods/path, but never validates a body or grants JWT',()=>{
 const {operations}=auditSalesWriteFiles();
 const list=operations.map(x=>({operationId:x.operationId,method:x.method,path:x.path,
   pathParameters:Object.fromEntries(x.pathParameterNames.map(name=>[name,name==='change_id'
     ? {type:'integer',minimum:1,maximum:2147483647}:{type:'string',format:'uuid'}])),query:{}}));
 const hash=reviewedOperationDigest(list); // NOT PERSISTED NOR MOUNTED
 const compiled=compileReviewedBrowserPolicy(list,hash);
 const cases=[
  ['POST',prefix+`leads/${lead}/status/`,'crm_sales_lead_status'],
  ['POST',prefix+`leads/${lead}/convert/`,'crm_sales_lead_convert'],
  ['POST',prefix+`deals/${deal}/stage/`,'crm_sales_deal_stage'],
  ['POST',prefix+`deals/${deal}/stage-changes/15/undo/`,'crm_sales_deal_stage_undo'],
  ['PUT',prefix+`deals/${deal}/follow-up/`,'crm_sales_deal_follow_up'],
 ];
 for(const [method,path,id] of cases)assert.equal(compiled.admit(method,path)?.operationId,id);
 for(const [method,path] of cases){
  assert.equal(compiled.admit('GET',path),null);
  assert.equal(compiled.admit(method,path+'?ids='),null);
  assert.equal(compiled.admit(method,path.replace(project,'bad-project')),null);
 }
 for(const path of [prefix+`deals/${deal}/stage-changes/0/undo/`,
   prefix+`deals/${deal}/stage-changes/-1/undo/`,
   prefix+`deals/${deal}/stage-changes/2147483648/undo/`]){
   assert.equal(compiled.admit('POST',path),null,path);
 }
 assert.throws(()=>compileReviewedBrowserPolicy(list,'0'.repeat(64)),/manifest|digest/i);
});

test('browser source approval marker cannot become an approved mutation flag',()=>{
 const p=clone(proposal);p.state='APPROVED';
 rejected(source,p,/S1C_SOURCE_ONLY_NOT_RUNTIME_APPROVED/);
 const q=clone(source);q.paths[proposal.operations[0].path].post['x-cfg-browser']=true;
 rejected(q,proposal,/browser admission|write browser grant/);
});

test('every unreviewed write addition, removal or method alteration fails the source audit',()=>{
 const p=clone(proposal);p.operations.pop();
 rejected(source,p,/deep|equal/i);
 const q=clone(proposal);q.operations[0].method='GET';
 rejected(source,q,/equal|POST/i);
 const r=clone(proposal);r.operations[1].path='/apix/crm/other/';
 rejected(source,r,/equal/i);
});

test('changing version/idempotency/body schema or 409/403 semantics invalidates admission',()=>{
 const path=proposal.operations[0].path;
 const q=clone(source);q.components.schemas.LeadStatus.properties.expectedVersion.minimum=0;
 rejected(q,proposal,/deep|equal/i);
 const r=clone(source);delete r.components.schemas.LeadStatus.properties.commandId;
 rejected(r,proposal,/deep|equal/i);
 const s=clone(source);delete s.paths[path].post.responses['409'];
 rejected(s,proposal,/denial and conflict/);
 const t=clone(source);delete t.paths[path].post.responses['403'];
 rejected(t,proposal,/denial and conflict/);
});

test('optional final confirmation cannot be widened or automatically required',()=>{
 const a=clone(source);a.components.schemas.StageMove.properties.confirmFinal.default=true;
 rejected(a,proposal,/deep|equal/i);
 const b=clone(source);b.components.schemas.StageMove.required.push('confirmFinal');
 rejected(b,proposal,/deep|equal/i);
 const c=clone(source);c.components.schemas.StageUndo.properties.confirmFinal.type='string';
 rejected(c,proposal,/deep|equal/i);
});

test('all body fields and path parameter types stay exact even for numeric change ID',()=>{
 const a=clone(source);a.components.schemas.LeadConvert.properties.evidence.maxLength=30000;
 rejected(a,proposal,/deep|equal/i);
 const d=clone(source);d.components.schemas.LeadConvert.properties.contactId={type:'string'};
 rejected(d,proposal,/deep|equal/i);
 const b=clone(source);b.paths[proposal.operations[3].path].post.parameters[0].schema={type:'string'};
 rejected(b,proposal,/deep|equal/i);
 const c=clone(source);c.components.schemas.FollowUp.properties.on.nullable=false;
 rejected(c,proposal,/deep|equal/i);
});

test('source-only writes never claim a current account/session, Origin check, or a send/quote right',()=>{
 for(const op of auditSalesWriteFiles().operations){
  assert.ok(!('approvedSha256' in op));
  assert.ok(!('apiKey' in op));
  assert.ok(!('actorId' in op));
  assert.ok(!('send' in op));
 }
});
