import assert from 'node:assert/strict';
import test from 'node:test';
import { projectSalesWriteBody, sourceOnlySalesWriteOperations } from '../../app/_lib/gateway/sales-write-contract.mjs';

const command='11111111-1111-4111-8111-111111111111';
const person='22222222-2222-4222-8222-222222222222';
const common=()=>({commandId:command,expectedVersion:7});
const cases={
 crm_sales_lead_status:{...common(),status:'qualified'},
 crm_sales_lead_convert:{...common(),contactId:person,pipeline:'buyers',evidence:'Reviewed customer permission',dealName:'Synthetic lead',followUpOn:'2026-12-10'},
 crm_sales_deal_stage:{...common(),stage:'considering',evidence:'Human reviewed stage evidence',confirmFinal:false},
 crm_sales_deal_stage_undo:{...common(),evidence:'Human reviewed undo receipt',confirmFinal:false},
 crm_sales_deal_follow_up:{...common(),on:'2026-12-10'},
};
const copy=x=>structuredClone(x);
const reject=(kind,b,label)=>assert.equal(projectSalesWriteBody(kind,b),null,label);

test('exact five source-owned mutations have one reviewed body each; NO live transport',()=>{
 assert.deepEqual(sourceOnlySalesWriteOperations,Object.keys(cases));
 for(const [op,body] of Object.entries(cases)){
   assert.deepEqual(projectSalesWriteBody(op,body),body,op);
 }
 reject('crm_sales_leads',cases.crm_sales_lead_status);
 reject('crm_assistant_send',cases.crm_sales_deal_stage);
});

test('all commands require canonical command UUID, safe integer expectedVersion and exact fields',()=>{
 for(const [op,b] of Object.entries(cases)) {
   for(const bad of ['not-uuid','AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA',null]){
     const x=copy(b);x.commandId=bad;reject(op,x,op+' commandId');
   }
   for(const bad of [0,-1,1.5,'7',null,Number.MAX_SAFE_INTEGER+1]){
     const x=copy(b);x.expectedVersion=bad;reject(op,x,op+' version');
   }
   for(const key of ['commandId','expectedVersion']){
     const x=copy(b);delete x[key];reject(op,x,op+' missing '+key);
   }
   const plus=copy(b);plus.internalAdmin=true;reject(op,plus,op+' extra field');
 }
});

test('non-plain body, forbidden list/assistant operation and invalid schema fail closed',()=>{
 for(const bad of [null,[],42,'hello',new Date(),Object.create(Date.prototype)]){
   reject('crm_sales_lead_status',bad);
 }
 reject('crm_sales_board',cases.crm_sales_lead_status);
 reject('crm_sales_deal_stage',Object.assign(Object.create(null),cases.crm_sales_deal_stage,{unreviewed:1}));
});

test('status change cannot hand-set converted, and no unreviewed choice can be sent',()=>{
 const statuses=['new','contacted','qualified','not_now','spam'];
 for(const status of statuses) assert.deepEqual(projectSalesWriteBody('crm_sales_lead_status',{...common(),status}),{...common(),status});
 for(const status of ['converted','new-status','CLOSED','',null]) reject('crm_sales_lead_status',{...common(),status});
});

test('Convert must use an existing canonical project contact, reviewed pipeline and required evidence',()=>{
 const b=cases.crm_sales_lead_convert;
 const bad=[
  x=>x.contactId='invalid',x=>x.pipeline='bad pipeline',x=>x.pipeline='..',
  x=>x.pipeline='a'.repeat(65),x=>x.evidence='  ',x=>x.evidence='x'.repeat(10001),
  x=>x.evidence='unexpected\u0000',x=>x.dealName='x'.repeat(256),
  x=>x.followUpOn='2026-02-30',x=>x.followUpOn='2026-12-50',
 ];
 for(let i=0;i<bad.length;i++){const x=copy(b);bad[i](x);reject('crm_sales_lead_convert',x,'convert '+i);}
 const required=copy(b);delete required.dealName;delete required.followUpOn;
 assert.deepEqual(projectSalesWriteBody('crm_sales_lead_convert',required),required);
});

test('Stage and Undo require nonblank evidence; source-only never accepts final confirmation',()=>{
 for(const op of ['crm_sales_deal_stage','crm_sales_deal_stage_undo']){
   const b=cases[op];
   for(const bad of [' ','','x'.repeat(10001),'bad\u0000fact']){
     const x=copy(b);x.evidence=bad;reject(op,x,op+' evidence');
   }
   const yes=copy(b);yes.confirmFinal=true;reject(op,yes,op+' final flag');
   const missing=copy(b);delete missing.confirmFinal;
   assert.deepEqual(projectSalesWriteBody(op,missing),missing);
 }
 for(const stage of ['', 'two words', '../other', 'x'.repeat(65),null]){
   const x=copy(cases.crm_sales_deal_stage);x.stage=stage;reject('crm_sales_deal_stage',x);
 }
});

test('FollowUpOn and on carry real Gregorian day or explicit null, not guessed dates',()=>{
 const valid=[null,'2026-12-10','2024-02-29'];
 for(const day of valid){
   assert.deepEqual(projectSalesWriteBody('crm_sales_deal_follow_up',{...common(),on:day}),{...common(),on:day});
   assert.deepEqual(projectSalesWriteBody('crm_sales_lead_convert',{...cases.crm_sales_lead_convert,followUpOn:day}),
     {...cases.crm_sales_lead_convert,followUpOn:day});
 }
 for(const bad of ['2026-02-30','2026-2-10','2030-00-02','not-date',undefined]){
   reject('crm_sales_deal_follow_up',{...common(),on:bad});
 }
});

test('immutable command projection never adds defaults, timestamps, ids, grants or automatic send',()=>{
 const source={...cases.crm_sales_lead_convert};
 const projected=projectSalesWriteBody('crm_sales_lead_convert',source);
 assert.deepEqual(projected,source);
 assert.equal('actorId' in projected,false);
 assert.equal('tenantId' in projected,false);
 assert.equal('sendEmail' in projected,false);
 assert.equal('partnerGrant' in projected,false);
});
