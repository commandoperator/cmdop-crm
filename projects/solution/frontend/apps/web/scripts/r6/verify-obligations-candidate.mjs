/**
 * Source-only read contract; intentionally separate from browserAllow.
 * The whole OpenAPI CRM tag contains mutations, send and assistant tools.
 * No application route imports this file or the candidate JSON.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
const base=new URL('./',import.meta.url);
const specFile=new URL('../../app/_lib/api/generated/openapi.json',base);
const proposalFile=new URL('./obligations-read-proposal.json',base);
const SRC='/apix/crm/tenants/{tenant_id}/projects/{project_id}/workspace/obligations/';
const SCHEMAS=['Obligations','ObligationSource','ObligationItem','ObligationKindEnum','SourceCoverageEnum'];
const SCOPE_FIELDS=['project_id','tenant_id'];
const FIELDS={
  Obligations:['today','sources','items'],
  ObligationSource:['id','kinds','coverage','truncated'],
  ObligationItem:['id','kind','sourceId','contactId','contactName','dealId','dealName','dueOn','revision'],
};
const isPlain=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
const equalKeys=(object,expected)=>isPlain(object)&&JSON.stringify(Object.keys(object).sort())===JSON.stringify([...expected].sort());
const sha=x=>createHash('sha256').update(x).digest('hex');
// Offline schema-review snapshot, NOT a browser permission or proxy digest.
const REVIEWED_SCHEMA_SHA256='ee5d0990082643d5d09b53ee2a971867aa8ca2876ffb83e1002ee592c0f15a3a';

export function auditObligationsSource(spec,proposal) {
  assert.ok(isPlain(spec?.paths) && isPlain(spec?.components?.schemas),'OpenAPI document missing');
  assert.equal(proposal?.schemaVersion,1);
  assert.equal(proposal?.status,'CANDIDATE_ONLY_NOT_APPROVED','a candidate is not a permission');
  assert.equal(proposal.method,'GET');
  assert.equal(proposal.operationId,'crm_workspace_obligations');
  assert.equal(proposal.path,SRC);
  assert.equal(proposal.responseSchema,'Obligations');
  assert.equal(proposal.maxResponseBytes,262144,'response cap widened or weakened');
  assert.deepEqual(proposal.maxItemsBySource,{mail:200,deals:200,tasks:0});
  assert.deepEqual(proposal.sources,['mail','deals','tasks']);
  assert.equal(typeof proposal.admissionGate,'string');
  assert.match(proposal.admissionGate,/^NOT_APPROVED:/);
  const path=spec.paths[SRC];
  assert.ok(path && isPlain(path.get),'reviewed GET missing');
  const operation=path.get;
  assert.equal(operation.operationId,proposal.operationId);
  assert.deepEqual(operation.tags,['crm']);
  assert.equal(operation['x-cfg-browser'],undefined,'new upstream grant requires a separate review');
  assert.equal(operation.requestBody,undefined);
  assert.deepEqual(Object.keys(path).filter(x=>['get','post','put','patch','delete'].includes(x)),['get'],
    'this reviewed URL acquired a mutation method');
  assert.ok(Array.isArray(operation.parameters) && operation.parameters.length===2,'only two required UUIDs');
  assert.deepEqual(operation.parameters.map(x=>x.name).sort(),SCOPE_FIELDS);
  for(const p of operation.parameters){
    assert.equal(p.in,'path');assert.equal(p.required,true);assert.equal(p.schema?.type,'string');
    assert.equal(p.schema?.format,'uuid');assert.ok(equalKeys(p.schema,['type','format']),'unexpected input shape');
  }
  assert.equal(operation.responses?.['200']?.content?.['application/json']?.schema?.$ref,
    '#/components/schemas/Obligations');
  for(const status of ['401','403'])assert.ok(operation.responses[status],'auth or grant refusal removed');
  const schemas=Object.fromEntries(SCHEMAS.map(name=>[name,spec.components.schemas[name]]));
  for(const name of SCHEMAS)assert.ok(isPlain(schemas[name]),`missing ${name}`);
  for(const [name,keys] of Object.entries(FIELDS)){
    assert.equal(schemas[name].type,'object');
    assert.deepEqual(Object.keys(schemas[name].properties).sort(),[...keys].sort(),
      `${name} acquired an unreviewed field`);
    assert.deepEqual([...schemas[name].required].sort(),[...keys].sort(),`${name} has optional fields`);
  }
  assert.deepEqual(schemas.ObligationKindEnum.enum,['reply','followup','promised','waiting']);
  assert.deepEqual(schemas.SourceCoverageEnum.enum,['complete','incomplete','unavailable']);
  assert.equal(schemas.ObligationItem.properties.contactId.nullable,true);
  assert.equal(schemas.ObligationItem.properties.dealId.nullable,true);
  assert.equal(schemas.ObligationItem.properties.dueOn.nullable,true);
  assert.equal(schemas.ObligationItem.properties.dueOn.format,'date');
  assert.equal(schemas.Obligations.properties.today.format,'date');
  assert.equal(schemas.Obligations.properties.items.type,'array');
  assert.equal(schemas.Obligations.properties.sources.type,'array');
  const reviewedShape={operation:{path:SRC,...operation},schemas};
  const shapeSha256=sha(JSON.stringify(reviewedShape));
  assert.equal(shapeSha256,REVIEWED_SCHEMA_SHA256,'Obligations schema changed since offline review');
  return {shapeSha256,sourceCount:proposal.sources.length,
    itemCeiling:proposal.maxItemsBySource.mail+proposal.maxItemsBySource.deals+proposal.maxItemsBySource.tasks,
    operationId:operation.operationId};
}
export function auditFiles(){
 const specText=readFileSync(specFile,'utf8');
 const source=auditObligationsSource(JSON.parse(specText),JSON.parse(readFileSync(proposalFile,'utf8')));
 return {...source,specSha256:sha(specText)};
}
if(process.argv[1]&&fileURLToPath(import.meta.url)===process.argv[1]){
 const r=auditFiles();console.log('OBLIGATIONS CANDIDATE ONLY',JSON.stringify(r));
 console.log('NO BROWSER GRANT: response projector, stage approval, JWT/revocation and independently pinned digest still required.');
}
