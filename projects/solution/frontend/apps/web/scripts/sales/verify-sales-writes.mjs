/**
 * Audit. The runtime strict proxy STILL admits only its original
 * three read-only GETs. Do not mount these mutation records or derive a runtime
 * approved digest from current OpenAPI. Product human consent, Origin, 409 and
 * sender effects must be demonstrated under a separate review.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { qualifySalesReadCandidates } from './verify-sales-candidates.mjs';
import { qualifySalesLists } from './verify-sales-lists.mjs';

const ids=[
 'crm_sales_lead_status','crm_sales_lead_convert','crm_sales_deal_stage',
 'crm_sales_deal_stage_undo','crm_sales_deal_follow_up',
];
const input={
  crm_sales_lead_status:['commandId','expectedVersion','status'],
  crm_sales_lead_convert:['commandId','contactId','dealName','evidence','expectedVersion','followUpOn','pipeline'],
  crm_sales_deal_stage:['commandId','confirmFinal','evidence','expectedVersion','stage'],
  crm_sales_deal_stage_undo:['commandId','confirmFinal','evidence','expectedVersion'],
  crm_sales_deal_follow_up:['commandId','expectedVersion','on'],
};
const required={
  crm_sales_lead_status:['commandId','expectedVersion','status'],
  crm_sales_lead_convert:['commandId','contactId','evidence','expectedVersion','pipeline'],
  crm_sales_deal_stage:['commandId','evidence','expectedVersion','stage'],
  crm_sales_deal_stage_undo:['commandId','evidence','expectedVersion'],
  crm_sales_deal_follow_up:['commandId','expectedVersion','on'],
};
const sourcePath=new URL('../../app/_lib/api/generated/openapi.json',import.meta.url);
const proposalPath=new URL('./sales-write-candidates.json',import.meta.url);
const pathIds={
  crm_sales_lead_status:['lead_id','project_id','tenant_id'],
  crm_sales_lead_convert:['lead_id','project_id','tenant_id'],
  crm_sales_deal_stage:['deal_id','project_id','tenant_id'],
  crm_sales_deal_stage_undo:['change_id','deal_id','project_id','tenant_id'],
  crm_sales_deal_follow_up:['deal_id','project_id','tenant_id'],
};
const plain=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
export function qualifySalesWrites(spec,proposal,readProposal,listsProposal){
  // Full ten-operation inventory + both read-only source slices remain frozen.
  qualifySalesReadCandidates(spec,readProposal);
  qualifySalesLists(spec,listsProposal,readProposal);
  assert.equal(proposal?.schemaVersion,1);
  assert.equal(proposal?.state,'S1C_SOURCE_ONLY_NOT_RUNTIME_APPROVED');
  assert.deepEqual(proposal?.operations?.map(x=>x.operationId),ids);
  const out=[];
  for(const candidate of proposal.operations){
    assert.deepEqual(Object.keys(candidate).sort(),['method','operationId','path','requestSchema','responseSchema'].sort());
    const id=candidate.operationId;
    const found=Object.entries(spec.paths).flatMap(([path,methods])=>
      Object.entries(methods).filter(([method,op])=>plain(op)&&op.operationId===id).map(([method,op])=>({path,method:method.toUpperCase(),op})));
    assert.equal(found.length,1,'one expected source operation');
    const {path,method,op}=found[0];
    assert.equal(candidate.path,path);
    assert.equal(candidate.method,method);
    assert.equal(method,id==='crm_sales_deal_follow_up'?'PUT':'POST');
    assert.equal(candidate.requestSchema,op.requestBody?.content?.['application/json']?.schema?.$ref?.split('/').at(-1));
    assert.equal(candidate.responseSchema,op.responses?.['200']?.content?.['application/json']?.schema?.$ref?.split('/').at(-1));
    assert.equal(op.requestBody?.required,true);
    assert.equal(op['x-cfg-browser'],undefined,'write browser grant is not source-authorized');
    assert.equal(op.tags?.includes('crm'),true);
    assert.ok(['400','401','403','409'].every(n=>op.responses?.[n]),'denial and conflict responses must remain');
    const params=op.parameters;
    assert.deepEqual(params?.map(x=>x.name).sort(),pathIds[id]);
    for(const p of params){
      assert.equal(p.in,'path');assert.equal(p.required,true);
      assert.deepEqual(p.schema,p.name==='change_id'?{type:'integer'}:{type:'string',format:'uuid'});
    }
    const schema=spec.components.schemas[candidate.requestSchema];
    assert.equal(schema?.type,'object');
    assert.deepEqual(Object.keys(schema.properties).sort(),input[id]);
    assert.deepEqual([...schema.required].sort(),required[id]);
    assert.equal(schema.properties.commandId?.format,'uuid');
    assert.deepEqual(schema.properties.expectedVersion,{type:'integer',minimum:1});
    if(id==='crm_sales_deal_stage'||id==='crm_sales_deal_stage_undo'){
      assert.deepEqual(schema.properties.confirmFinal,{type:'boolean',default:false});
    }
    if('evidence' in schema.properties){
      assert.deepEqual(schema.properties.evidence,{type:'string',maxLength:10000});
    }
    if('stage' in schema.properties){
      assert.deepEqual(schema.properties.stage,{type:'string',maxLength:64,pattern:'^[-a-zA-Z0-9_]+$'});
    }
    if('pipeline' in schema.properties){
      assert.deepEqual(schema.properties.pipeline,{type:'string',maxLength:64,pattern:'^[-a-zA-Z0-9_]+$'});
    }
    if('status' in schema.properties){
      assert.equal(schema.properties.status.$ref,'#/components/schemas/SalesLeadStatusEnum');
      assert.deepEqual(spec.components.schemas.SalesLeadStatusEnum.enum,
        ['new','contacted','qualified','not_now','spam','converted']);
    }
    if('contactId' in schema.properties){
      // Null makes a new person from the inquiry itself.
      const {description,...contactId}=schema.properties.contactId;
      assert.deepEqual(contactId,{type:'string',format:'uuid',nullable:true});
    }
    if('status' in schema.properties){
      assert.equal(candidate.requestSchema,'LeadStatus');
    }
    if('on' in schema.properties){
      assert.deepEqual(schema.properties.on,{type:'string',format:'date',nullable:true});
    }
    if('followUpOn' in schema.properties){
      assert.deepEqual(schema.properties.followUpOn,{type:'string',format:'date',nullable:true});
    }
    if('dealName' in schema.properties){
      assert.deepEqual(schema.properties.dealName,{type:'string',default:'',maxLength:255});
    }
    out.push({operationId:id,method,path,requestSchema:candidate.requestSchema,
      responseSchema:candidate.responseSchema,pathParameterNames:pathIds[id]});
  }
  return out;
}

export function auditSalesWriteFiles(){
 const source=readFileSync(sourcePath,'utf8');
 const json=name=>JSON.parse(readFileSync(new URL(name,import.meta.url),'utf8'));
 const operations=qualifySalesWrites(JSON.parse(source),json('./sales-write-candidates.json'),
   json('./sales-read-candidates.json'),json('./sales-list-candidates.json'));
 return { operations, specSha256:createHash('sha256').update(source).digest('hex'),status:'SOURCE_ONLY' };
}

if(process.argv[1]&&fileURLToPath(import.meta.url)===process.argv[1]){
 const x=auditSalesWriteFiles();console.log(`S1C_SOURCE_ONLY ${x.operations.length} versioned write contracts; OpenAPI ${x.specSha256}`);
 console.log('No browser route, static digest, mutation permission, provider send or idempotent retry configured.');
}
