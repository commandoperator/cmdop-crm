import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { compileReviewedBrowserPolicy, reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';
import { auditSalesReadFiles, qualifySalesReadCandidates } from './verify-sales-candidates.mjs';

const source=JSON.parse(readFileSync(new URL('../../app/_lib/api/generated/openapi.json',import.meta.url),'utf8'));
const proposal=JSON.parse(readFileSync(new URL('./sales-read-candidates.json',import.meta.url),'utf8'));
const copy=x=>structuredClone(x);
const refused=(s,p,pattern)=>assert.throws(()=>qualifySalesReadCandidates(s,p),pattern);
const paths={
 access:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/access/',
 lead:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/{lead_id}/',
 deal:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/deals/{deal_id}/',
};
const requestOp=(s,p)=>s.paths[p].get;
const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const lead='33333333-3333-4333-8333-333333333333';
const deal='44444444-4444-4444-8444-444444444444';

test('real generated OpenAPI has exactly three audited Sales GETs, no runtime grant',()=>{
 const actual=auditSalesReadFiles();
 assert.equal(actual.state,'SOURCE_ONLY');
 assert.equal(actual.specSha256,'512b1ef5acb4bb9d043a9dcd2be7750127798c4091bf19af7d85e556388a2f75');
 assert.deepEqual(actual.candidate.map(x=>x.operationId),['crm_sales_access','crm_sales_lead','crm_sales_deal']);
 assert.ok(actual.candidate.every(x=>x.method==='GET'&&Object.keys(x.query).length===0));
});

test('test-only official strict compiler admits only three UUID GET shapes; not an approval',()=>{
 const candidates=auditSalesReadFiles().candidate;
 const digest=reviewedOperationDigest(candidates); // test-only, NOT a static runtime approval
 const policy=compileReviewedBrowserPolicy(candidates,digest);
 const access=`/api/apix/crm/tenants/${tenant}/projects/${project}/sales/access/`;
 const leadPath=`/api/apix/crm/tenants/${tenant}/projects/${project}/sales/leads/${lead}/`;
 const dealPath=`/api/apix/crm/tenants/${tenant}/projects/${project}/sales/deals/${deal}/`;
 for(const [input,id] of [[access,'crm_sales_access'],[leadPath,'crm_sales_lead'],[dealPath,'crm_sales_deal']]){
   assert.equal(policy.admit('GET',input)?.operationId,id);
 }
 for(const input of [access+'?foo=bar',access+'?ids=',access+'?x=1&x=2',
   leadPath.replace(lead,'bad-id'),dealPath.replace(deal,'not-uuid'),
   `/api/apix/crm/tenants/${tenant}/projects/${project}/sales/board/`,
   `/api/apix/crm/tenants/${tenant}/projects/${project}/sales/leads/`,
   `/api/apix/crm/tenants/${tenant}/projects/${project}/sales/deals/${deal}/stage/`,
   access.slice(4)]) assert.equal(policy.admit('GET',input),null,input);
 for(const method of ['POST','PUT','PATCH','DELETE','HEAD','OPTIONS']) assert.equal(policy.admit(method,access),null,method);
 assert.throws(()=>compileReviewedBrowserPolicy(candidates,'0'.repeat(64)),/digest|manifest/i);
});

test('new/removed Sales operation, write substitution and candidate growth are rejected',()=>{
 const s=copy(source);s.paths['/apix/crm/test-sales/']={get:{operationId:'crm_sales_anything'}};
 refused(s,proposal,/unreviewed new/);
 const p=copy(proposal);p.operations.push({operationId:'crm_sales_lead_convert',method:'POST',
   path:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/{lead_id}/convert/',
   responseSchema:'LeadState'});
 refused(source,p,/deep|diff|equal|operation/i);
 const q=copy(proposal);q.state='APPROVED';refused(source,q,/SOURCE_ONLY_NOT_RUNTIME_APPROVED/);
});

test('unreviewed query, header, body and parameters cannot silently enter a safe read',()=>{
 const s=copy(source);requestOp(s,paths.access).parameters.push({name:'status',in:'query',schema:{type:'string'}});
 refused(s,proposal,/unreviewed path or query/);
 const q=copy(source);requestOp(q,paths.deal).parameters[0].schema={type:'string'};
 refused(q,proposal,/deep|diff|equal/i);
 const h=copy(source);requestOp(h,paths.lead).requestBody={required:true};
 refused(h,proposal,/GET must not carry body/);
 const d=copy(source);requestOp(d,paths.lead).parameters[0].required=false;
 refused(d,proposal,/true/);
});

test('method, route and response-schema drift require a new product review',()=>{
 const s=copy(source);s.paths[paths.access].post=s.paths[paths.access].get;delete s.paths[paths.access].get;
 refused(s,proposal,/GET/);
 const p=copy(proposal);p.operations[0].path='/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/';
 refused(source,p,/exact reviewed Sales path/);
 const r=copy(source);requestOp(r,paths.access).responses['200'].content['application/json'].schema.$ref='#/components/schemas/LeadPage';
 refused(r,proposal,/response shape changed/);
});

test('independent 401/403 response contract and framework version cannot disappear',()=>{
 const s=copy(source);delete requestOp(s,paths.access).responses['403'];refused(s,proposal,/auth\/denial/);
 const q=copy(source);q.info['x-cfg-contract']='2.3.500';refused(q,proposal,/generated framework contract drift/);
});

test('unreviewed x-cfg-browser tag or duplicate operationId is an explicit failure',()=>{
 const s=copy(source);requestOp(s,paths.access)['x-cfg-browser']=true;refused(s,proposal,/no implicit browser admission/);
 const q=copy(source);q.paths['/apix/crm/duplicate/']={get:{operationId:'crm_sales_access'}};
 refused(q,proposal,/duplicate sales operationId/);
});

test('candidate cannot add a hidden field, change UUID schema or list scope',()=>{
 const p=copy(proposal);p.operations[0].allMethods=true;refused(source,p,/deep|diff|equal/i);
 const q=copy(source);requestOp(q,paths.access).parameters[0].schema={type:'string',format:'uuid',pattern:'.*'};
 refused(q,proposal,/deep|diff|equal/i);
 const r=copy(proposal);r.operations.reverse();refused(source,r,/deep|diff|equal|operation/i);
});
