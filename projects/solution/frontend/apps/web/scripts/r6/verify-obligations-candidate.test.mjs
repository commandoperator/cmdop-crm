import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {auditObligationsSource,auditFiles} from './verify-obligations-candidate.mjs';
const spec=JSON.parse(readFileSync(new URL('../../app/_lib/api/generated/openapi.json',import.meta.url),'utf8'));
const candidate=JSON.parse(readFileSync(new URL('./obligations-read-proposal.json',import.meta.url),'utf8'));
const copy=x=>structuredClone(x);
const path=candidate.path;
const assertDenied=(s,p,description)=>assert.throws(()=>auditObligationsSource(s,p),undefined,description);

test('one GET project-scoped candidate, exact 3-source and 400-item budget',()=>{
 const a=auditFiles();
 assert.equal(a.operationId,'crm_workspace_obligations');
 assert.equal(a.sourceCount,3); assert.equal(a.itemCeiling,400);
 assert.match(a.shapeSha256,/^[a-f0-9]{64}$/);
 assert.equal(candidate.status,'CANDIDATE_ONLY_NOT_APPROVED');
});
test('no expanded operation, write method or automatic browser grant',()=>{
 const p=copy(candidate);p.operationId='crm_assistant_ask';assertDenied(spec,p,'command not approved');
 const a=copy(spec);a.paths[path].post={operationId:'unexpected'};assertDenied(a,candidate,'write route not approved');
 const b=copy(spec);b.paths[path].get['x-cfg-browser']=true;assertDenied(b,candidate,'no auto grant');
});
test('no unknown query, path value or response shape',()=>{
 const a=copy(spec);a.paths[path].get.parameters.push({name:'all',in:'query',schema:{type:'string'}});assertDenied(a,candidate,'unreviewed query');
 const b=copy(spec);b.paths[path].get.parameters[0].schema={type:'string'};assertDenied(b,candidate,'UUID required');
 const c=copy(spec);c.paths[path].get.responses[200].content['application/json'].schema.$ref='#/components/schemas/SalesAccess';assertDenied(c,candidate,'response shape changed');
});
test('identity, source coverage and fields cannot become optional or grow',()=>{
 const a=copy(spec);a.components.schemas.ObligationItem.properties.customerSecret={type:'string'};assertDenied(a,candidate,'new PII field');
 const b=copy(spec);b.components.schemas.ObligationSource.required.pop();assertDenied(b,candidate,'coverage must remain explicit');
 const c=copy(spec);c.components.schemas.ObligationKindEnum.enum.push('delete');assertDenied(c,candidate,'new kind');
});
test('known fields changing type, min/max or semantics fail on the pinned schema review',()=>{
 const a=copy(spec);a.components.schemas.ObligationItem.properties.contactName.type='integer';assertDenied(a,candidate,'type drift');
 const b=copy(spec);b.components.schemas.Obligations.properties.today.format='date-time';assertDenied(b,candidate,'date drift');
 const c=copy(spec);c.components.schemas.ObligationItem.properties.revision.maxLength=100000;assertDenied(c,candidate,'field constraint drift');
});
test('caps, sources, and status cannot be widened or silently approved',()=>{
 const p=copy(candidate);p.maxResponseBytes=1024*1024;assertDenied(spec,p,'oversized body budget');
 const q=copy(candidate);q.maxItemsBySource.mail=100000;assertDenied(spec,q,'unbounded mail');
 const s=copy(candidate);s.sources.push('crm-internal');assertDenied(spec,s,'new source');
 const t=copy(candidate);t.status='APPROVED';assertDenied(spec,t,'not a runtime permission');
});
