/**
 * Source-only qualification; NOT a route, imported grant or runtime digest.
 * Binding a browser operation requires a separately pinned digest, product
 * response minimization, tenant/JWT/withdrawn scope proof and a new claim.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const allNames = Object.freeze([
  'crm_sales_access','crm_sales_board','crm_sales_deal','crm_sales_deal_follow_up',
  'crm_sales_deal_stage','crm_sales_deal_stage_undo','crm_sales_lead',
  'crm_sales_lead_attach','crm_sales_lead_convert','crm_sales_lead_status','crm_sales_lead_unconvert','crm_sales_leads',
]);
const readIds = Object.freeze(['crm_sales_access','crm_sales_lead','crm_sales_deal']);
const paths = Object.freeze({
  crm_sales_access:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/access/',
  crm_sales_lead:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/leads/{lead_id}/',
  crm_sales_deal:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/deals/{deal_id}/',
});
const responses = Object.freeze({
  crm_sales_access:'SalesAccess',crm_sales_lead:'LeadDetail',crm_sales_deal:'DealDetail',
});
const sourcePath = new URL('../../app/_lib/api/generated/openapi.json',import.meta.url);
const proposalPath = new URL('./sales-read-candidates.json',import.meta.url);
const isObject = x => x!==null && typeof x==='object' && !Array.isArray(x);
const same = (a,b) => JSON.stringify(a)===JSON.stringify(b);

export function qualifySalesReadCandidates(spec,proposal) {
  assert.equal(proposal?.schemaVersion,1);
  assert.equal(proposal.state,'S1A_SOURCE_ONLY_NOT_RUNTIME_APPROVED');
  assert.equal(proposal.upstreamPrefix,'/apix/crm');
  assert.equal(proposal.browserPrefixDecision,'Existing strict proxy uses /api; NO Sales operation imported into runtime manifest');
  assert.deepEqual(proposal.operations?.map(x=>x.operationId),readIds);
  assert.equal(spec.info?.['x-cfg-contract'],'2.3.415','generated framework contract drift');
  assert.ok(isObject(spec.paths));
  const discovered=new Map();
  for(const [path,methods] of Object.entries(spec.paths)) {
    for (const [method,op] of Object.entries(methods)) {
      if(!isObject(op) || !op.operationId?.startsWith('crm_sales_')) continue;
      assert.equal(discovered.has(op.operationId),false,'duplicate sales operationId');
      assert.equal(op['x-cfg-browser'],undefined,'no implicit browser admission');
      discovered.set(op.operationId,{path,method:method.toUpperCase(),op});
    }
  }
  assert.deepEqual([...discovered.keys()].sort(),allNames,'unreviewed new/removed Sales operation');
  const admitted=[];
  for(const candidate of proposal.operations) {
    assert.ok(isObject(candidate));
    assert.deepEqual(Object.keys(candidate).sort(),['method','operationId','path','responseSchema'].sort());
    const id=candidate.operationId;
    assert.equal(candidate.method,'GET','all operations strictly read-only');
    assert.equal(candidate.path,paths[id],'exact reviewed Sales path');
    assert.equal(candidate.responseSchema,responses[id],'schema drift');
    const found=discovered.get(id);
    assert.equal(found?.method,'GET');
    assert.equal(found.path,candidate.path);
    assert.equal(found.op.requestBody,undefined,'GET must not carry body');
    assert.equal(found.op.tags?.includes('crm'),true);
    const ps=found.op.parameters;
    const expectedNames=id==='crm_sales_access'?['project_id','tenant_id']:
      id==='crm_sales_lead'?['lead_id','project_id','tenant_id']:['deal_id','project_id','tenant_id'];
    assert.ok(Array.isArray(ps));
    assert.deepEqual(ps.map(p=>p.name).sort(),expectedNames,'unreviewed path or query');
    const pathParameters={};
    for(const p of ps) {
      assert.equal(p.in,'path','no search/headers here');
      assert.equal(p.required,true);
      assert.deepEqual(p.schema,{type:'string',format:'uuid'});
      pathParameters[p.name]={type:'string',format:'uuid'};
    }
    const ok=found.op.responses?.['200']?.content?.['application/json']?.schema?.$ref;
    assert.equal(ok,`#/components/schemas/${candidate.responseSchema}`,'response shape changed');
    assert.ok(found.op.responses?.['401'] && found.op.responses?.['403'],'auth/denial semantics missing');
    admitted.push({operationId:id,method:'GET',path:candidate.path,
      pathParameters:Object.fromEntries(Object.entries(pathParameters).sort(([a],[b])=>a.localeCompare(b))),query:{}});
  }
  assert.equal(admitted.length,3);
  for(const k of allNames) if(!readIds.includes(k)) assert.equal(admitted.some(x=>x.operationId===k),false);
  return admitted;
}

export function auditSalesReadFiles() {
  const text=readFileSync(sourcePath,'utf8');
  const candidate=qualifySalesReadCandidates(JSON.parse(text),JSON.parse(readFileSync(proposalPath,'utf8')));
  return { candidate, specSha256:createHash('sha256').update(text).digest('hex'),state:'SOURCE_ONLY' };
}

if(process.argv[1]&&fileURLToPath(import.meta.url)===process.argv[1]) {
 const {candidate,specSha256}=auditSalesReadFiles();
 console.log(`SALES_S1A_SOURCE_ONLY: ${candidate.length} GET candidates (NOT mounted), OpenAPI sha256=${specSha256}`);
 console.log('5 mutation commands and 2 unbounded-query reads excluded; independent buyer/JWT and projector review pending.');
}
