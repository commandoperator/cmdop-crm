import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { reviewedOperationDigest, compileReviewedBrowserPolicy } from '@djangocfg/nextjs/api-proxy';
import { auditSalesListFiles,qualifySalesLists } from './verify-sales-lists.mjs';

const source=JSON.parse(readFileSync(new URL('../../app/_lib/api/generated/openapi.json',import.meta.url),'utf8'));
const proposal=JSON.parse(readFileSync(new URL('./sales-list-candidates.json',import.meta.url),'utf8'));
const baseProposal=JSON.parse(readFileSync(new URL('./sales-read-candidates.json',import.meta.url),'utf8'));
const clone=x=>structuredClone(x);
const rejected=(s,p,re)=>assert.throws(()=>qualifySalesLists(s,p,baseProposal),re);
const tenant='11111111-1111-4111-8111-111111111111';
const project='22222222-2222-4222-8222-222222222222';
const prefix=`/api/apix/crm/tenants/${tenant}/projects/${project}/sales/`;

test('source only: exact native OpenAPI inventory and product GET subset',()=>{
 const {candidates,specSha256,state}=auditSalesListFiles();
 assert.equal(specSha256,'512b1ef5acb4bb9d043a9dcd2be7750127798c4091bf19af7d85e556388a2f75');
 assert.equal(state,'SOURCE_ONLY');
 assert.deepEqual(candidates.map(x=>x.operationId),['crm_sales_leads','crm_sales_board']);
 assert.equal(candidates[1].query.pipeline,undefined);
 assert.equal(candidates[0].query.limit.schema.maximum,50);
});

test('official compiler permits only bounded statuses, canonical limit 1..50 and lower-case UUID cursor',()=>{
 const {candidates}=auditSalesListFiles();
 const digest=reviewedOperationDigest(candidates); // TEST ONLY; never mounted/approved
 const policy=compileReviewedBrowserPolicy(candidates,digest);
 for(const suffix of ['', '?limit=1', '?limit=50', '?status=new', '?status=qualified&limit=50',
   '?after=33333333-3333-4333-8333-333333333333',
   '?status=converted&limit=5&after=33333333-3333-4333-8333-333333333333']){
   assert.equal(policy.admit('GET',prefix+'leads/'+suffix)?.operationId,'crm_sales_leads',suffix);
 }
 assert.equal(policy.admit('GET',prefix+'board/')?.operationId,'crm_sales_board');
 for(const suffix of ['?limit=0','?limit=51','?limit=01','?limit=1.0','?status=unreviewed',
   '?limit=20&limit=20','?ids=','?after=not-uuid','?limit=-1','?limit=500','?q=1',
   '?status=new&status=converted','?limit=1%30']){
   assert.equal(policy.admit('GET',prefix+'leads/'+suffix),null,suffix);
 }
 assert.equal(policy.admit('GET',prefix+'board/?pipeline=buyers'),null);
 assert.equal(policy.admit('GET',prefix+'board/?pipeline='),null);
 for(const method of ['POST','PATCH','PUT','HEAD','DELETE','OPTIONS']){
   assert.equal(policy.admit(method,prefix+'leads/'),null);
   assert.equal(policy.admit(method,prefix+'board/'),null);
 }
 assert.throws(()=>compileReviewedBrowserPolicy(candidates,'0'.repeat(64)),/digest|manifest/i);
});

test('unknown list/writes or broader dynamic pipeline choice cannot become a browser grant',()=>{
 const p=clone(proposal);
 p.operations[1].browserQuery={pipeline:{required:false,schema:{type:'string',enum:['buyers']}}};
 rejected(source,p,/product query policy expanded/);
 const q=clone(proposal);q.operations.push({operationId:'crm_sales_lead_convert',method:'POST',path:'/apix/crm/unknown'});
 rejected(source,q,/deep|equal|operation/i);
 const x=clone(proposal);x.state='APPROVED';rejected(source,x,/SOURCE_ONLY_NOT_RUNTIME_APPROVED/);
});

test('no change of source method, path, return type or auth denial can slip through',()=>{
 const s=clone(source);const path=proposal.operations[0].path;
 s.paths[path].post=s.paths[path].get;delete s.paths[path].get;
 rejected(s,proposal,/crm_sales_leads|undefined|null|equal/i);
 const p=clone(proposal);p.operations[0].path+='/';rejected(source,p,/equal|path/i);
 const q=clone(source);q.paths[path].get.responses['200'].content['application/json'].schema.$ref='#/components/schemas/LeadDetail';
 rejected(q,proposal,/equal/i);
 const r=clone(source);delete r.paths[path].get.responses['403'];rejected(r,proposal,/401|403|responses|value|falsy/i);
});

test('Django query parameter changes or permissions tags trigger a new review',()=>{
 const path=proposal.operations[0].path;
 const x=clone(source);x.paths[path].get.parameters.push({name:'scope',in:'query',schema:{type:'string'}});
 rejected(x,proposal,/deep|equal/);
 const s=clone(source);s.paths[path].get.parameters.find(x=>x.name==='limit').schema={type:'integer',minimum:1};
 rejected(s,proposal,/deep|equal/);
 const t=clone(source);t.paths[path].get['x-cfg-browser']=true;rejected(t,proposal,/implicit browser/);
});

test('the strict source query retains a single bounded status enum and integer max',()=>{
 const p=clone(proposal);p.operations[0].browserQuery.limit.schema.maximum=100;
 rejected(source,p,/product query policy expanded/);
 const r=clone(proposal);r.operations[0].browserQuery.status.schema.enum.push('other');
 rejected(source,r,/product query policy expanded/);
 const q=clone(proposal);q.operations[0].browserQuery.after={required:false,schema:{type:'string'}};
 rejected(source,q,/product query policy expanded/);
});

test('board source must remain one default pipeline and its two configured UUID paths',()=>{
 const p=clone(proposal);p.operations[1].browserQuery.pipeline={required:true,schema:{type:'string',enum:['buyers']}};
 rejected(source,p,/product query policy expanded/);
 const s=clone(source);s.paths[proposal.operations[1].path].get.parameters.find(x=>x.name==='pipeline').schema={type:'string',enum:['buyers']};
 rejected(s,proposal,/deep|equal/);
});
