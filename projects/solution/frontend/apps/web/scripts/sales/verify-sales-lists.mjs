/** Narrower product query than the Django backend offers. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { qualifySalesReadCandidates } from './verify-sales-candidates.mjs';

const openapiUrl=new URL('../../app/_lib/api/generated/openapi.json',import.meta.url);
const sourceUrl=new URL('./sales-list-candidates.json',import.meta.url);
const selected=['crm_sales_leads','crm_sales_board'];
const schemas={crm_sales_leads:'LeadPage',crm_sales_board:'Board'};
const paths={
 crm_sales_leads:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/',
 crm_sales_board:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/board/',
};
const pathSchema={ project_id:{type:'string',format:'uuid'},tenant_id:{type:'string',format:'uuid'} };
const leadsQuery={
  after:{required:false,schema:{type:'string',format:'uuid'}},
  limit:{required:false,schema:{type:'integer',minimum:1,maximum:50}},
  status:{required:false,schema:{type:'string',enum:['new','contacted','qualified','not_now','spam','converted']}},
};
const isObject=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);

export function qualifySalesLists(spec,proposal,baseProposal) {
  // Inventory and all five mutation refusals remain anchored to the first five reads.
  qualifySalesReadCandidates(spec,baseProposal);
  assert.equal(proposal?.schemaVersion,1);
  assert.equal(proposal.state,'S1B_SOURCE_ONLY_NOT_RUNTIME_APPROVED');
  assert.equal(proposal.upstreamPrefix,'/apix/crm');
  assert.deepEqual(proposal.operations?.map(x=>x.operationId),selected);
  assert.ok(isObject(spec.paths));
  const accepted=[];
  for(const candidate of proposal.operations) {
    const id=candidate.operationId;
    assert.deepEqual(Object.keys(candidate).sort(),['browserQuery','method','operationId','path','responseSchema'].sort());
    assert.equal(candidate.method,'GET');
    assert.equal(candidate.path,paths[id]);
    assert.equal(candidate.responseSchema,schemas[id]);
    const op=spec.paths[candidate.path]?.get;
    assert.equal(op?.operationId,id);
    assert.equal(op?.requestBody,undefined);
    assert.equal(op?.['x-cfg-browser'],undefined);
    assert.equal(op?.tags?.includes('crm'),true);
    assert.ok(op?.responses?.['401']&&op?.responses?.['403']);
    assert.equal(op?.responses?.['200']?.content?.['application/json']?.schema?.$ref,
      `#/components/schemas/${candidate.responseSchema}`);
    const query=id==='crm_sales_leads'?leadsQuery:{};
    assert.deepEqual(candidate.browserQuery,query,'product query policy expanded or drifted');
    const sourceParams=op.parameters;
    assert.deepEqual(sourceParams?.map(x=>x.name).sort(),id==='crm_sales_leads'
      ? ['after','limit','project_id','status','tenant_id']:['pipeline','project_id','tenant_id']);
    for(const p of sourceParams) {
      if(p.in==='path') {
        assert.equal(p.required,true);assert.deepEqual(p.schema,{type:'string',format:'uuid'});
      } else {
        assert.equal(p.in,'query');assert.equal(p.required,undefined);
        if(id==='crm_sales_leads') {
          assert.deepEqual(p.schema,p.name==='after'?{type:'string',format:'uuid'}:
            p.name==='limit'?{type:'integer'}:{type:'string'});
        } else {
          assert.equal(p.name,'pipeline');assert.deepEqual(p.schema,{type:'string'});
        }
      }
    }
    accepted.push({operationId:id,method:'GET',path:candidate.path,pathParameters:pathSchema,query});
  }
  assert.equal(accepted.length,2);
  return accepted;
}

export function auditSalesListFiles() {
 const text=readFileSync(openapiUrl,'utf8');const spec=JSON.parse(text);
 const proposal=JSON.parse(readFileSync(sourceUrl,'utf8'));
 const base=JSON.parse(readFileSync(new URL('./sales-read-candidates.json',import.meta.url),'utf8'));
 return { candidates:qualifySalesLists(spec,proposal,base),
   specSha256:createHash('sha256').update(text).digest('hex'),state:'SOURCE_ONLY' };
}

if(process.argv[1]&&fileURLToPath(import.meta.url)===process.argv[1]) {
 const {candidates,specSha256}=auditSalesListFiles();
 console.log(`SALES_S1B_SOURCE_ONLY: ${candidates.length} bounded list GET candidates; OpenAPI sha256=${specSha256}`);
 console.log('Board pipeline selector intentionally NOT admitted; 5 mutable Sales commands remain unmounted.');
}
