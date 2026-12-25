/** Offline approval drift test: the static digest cannot move with the live schema. */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { compileReviewedBrowserPolicy, reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';
import { auditFiles } from './verify-browser-candidates.mjs';
import { auditFiles as obligationsAudit } from './verify-obligations-candidate.mjs';
import { auditSalesReadFiles } from '../sales/verify-sales-candidates.mjs';
import { auditSalesListFiles } from '../sales/verify-sales-lists.mjs';
import { reviewedOperations, approvedSha256 } from '../../app/_lib/gateway/reviewed-operations.ts';

const tenant = '11111111-1111-4111-8111-111111111111';
const project = '22222222-2222-4222-8222-222222222222';
const path = `/api/apix/crm/tenants/${tenant}/projects/${project}/directory-access/`;

test('product-reviewed manifest exactly matches the independently inspected OpenAPI candidate', () => {
  const inspected = auditFiles();
  assert.equal(inspected.specSha256, '69965c1dcb8915986ccc8c7541c137f2db8a16b2da62b2c65a8c3a6312053943');
  assert.deepEqual(reviewedOperations.slice(0,2), inspected.candidate);
  assert.equal(inspected.candidate.length, 2);
  const obligations = obligationsAudit();
  assert.equal(obligations.specSha256, inspected.specSha256);
  assert.equal(obligations.shapeSha256, 'ee5d0990082643d5d09b53ee2a971867aa8ca2876ffb83e1002ee592c0f15a3a');
  assert.equal(obligations.operationId, reviewedOperations[2].operationId);
  assert.deepEqual(reviewedOperations[2], {
    operationId:'crm_workspace_obligations', method:'GET',
    path:'/apix/crm/tenants/{tenant_id}/projects/{project_id}/workspace/obligations/',
    pathParameters:{project_id:{type:'string',format:'uuid'},tenant_id:{type:'string',format:'uuid'}}, query:{},
  });
  assert.equal(reviewedOperationDigest(reviewedOperations.slice(0,3)),
    '91c1e7d15c2b76e2039511a374047677dab0c57906ec560d4a9a720fdf58cf18',
    'the previous three-get manifest cannot drift');
  const sales = auditSalesReadFiles();
  const lists = auditSalesListFiles();
  assert.equal(sales.specSha256, inspected.specSha256);
  assert.equal(lists.specSha256, inspected.specSha256);
  assert.deepEqual(reviewedOperations.slice(3),[...sales.candidate,...lists.candidates]);
  assert.equal(reviewedOperations.length,8);
  assert.equal(reviewedOperations.filter(x=>x.method!=='GET').length,0);
});

test('published-policy v3 digest is a static approval, not recomputed silently at startup', () => {
  assert.equal(approvedSha256, '606dea8c002cf4a590a191b5858f03dcfd8d7ea1291ff3a0ac4fa2a906afd36d');
  assert.equal(reviewedOperationDigest(reviewedOperations), approvedSha256);
  const policy = compileReviewedBrowserPolicy(reviewedOperations, approvedSha256);
  assert.deepEqual(policy.admit('GET', path), {
    operationId: 'crm_directory_access', upstreamPath: path.slice(4), search: '',
  });
  const obligationsPath = path.replace('/directory-access/', '/workspace/obligations/');
  assert.deepEqual(policy.admit('GET', obligationsPath), {
    operationId:'crm_workspace_obligations', upstreamPath:obligationsPath.slice(4), search:'',
  });
  for (const invalidObligations of [obligationsPath+'?ids=',obligationsPath+'?limit=1',
    obligationsPath.replace(project,'not-a-uuid')]) assert.equal(policy.admit('GET',invalidObligations),null);
  const salesRoot = `/api/apix/crm/tenants/${tenant}/projects/${project}/sales/`;
  const picked = ['access/','leads/','board/'];
  for (const tail of picked) assert.ok(policy.admit('GET',salesRoot+tail));
  assert.equal(policy.admit('GET',salesRoot+'leads/?status=qualified&limit=50')?.operationId,'crm_sales_leads');
  assert.equal(policy.admit('GET',salesRoot+'leads/?limit=51'),null);
  assert.equal(policy.admit('GET',salesRoot+'board/?pipeline=buyers'),null);
  assert.equal(policy.admit('GET',salesRoot+'leads/?q=buyer'),null);
  for (const method of ['POST','PUT','PATCH','DELETE','HEAD','OPTIONS']) {
    assert.equal(policy.admit(method,salesRoot+'access/'),null);
    assert.equal(policy.admit(method,salesRoot+'deals/44444444-4444-4444-8444-444444444444/stage/'),null);
  }
  for (const invalid of [path + '?ids=', path.replace(tenant, 'malformed'),
    path.replace(/^\/api/, ''), path.replace('directory-access/', 'assistant/threads/')]) {
    assert.equal(policy.admit('GET', invalid), null, invalid);
  }
  for (const method of ['POST', 'HEAD', 'OPTIONS', 'DELETE']) assert.equal(policy.admit(method, path), null);
});

test('changed operation set or path cannot reuse the frozen authorization digest', () => {
  const changed = structuredClone(reviewedOperations);
  changed[0].path = '/apix/crm/tenants/{tenant_id}/projects/{project_id}/assistant/threads/';
  assert.notEqual(reviewedOperationDigest(changed), approvedSha256);
  assert.throws(() => compileReviewedBrowserPolicy(changed, approvedSha256), /manifest differs/);
  changed[0].path = reviewedOperations[0].path;
  changed.push({ ...reviewedOperations[0], operationId: 'new-browser-write', method: 'POST' });
  assert.throws(() => compileReviewedBrowserPolicy(changed, approvedSha256), /manifest differs/);
});
