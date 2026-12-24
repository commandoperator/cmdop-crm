import assert from 'node:assert/strict';
import test from 'node:test';
import { productionOrigin } from '@reforms-crm/deployment-profiles';
import { consumerAgrees, organizationsFrom, workspacePath } from '../../app/_workspace/workspace-organizations.ts';
import { forwardSignIn } from '../../app/_lib/sign-in-transport.ts';

// A person in two organizations (Team A, Team B) opens a project under that project's organization.
const teamA = '11111111-1111-4111-8111-111111111111';
const teamB = '22222222-2222-4222-8222-222222222222';
const project = 'abcdef33-3333-4333-8333-333333333333';

test('a project page asks for its own organization; the list asks for all', () => {
  assert.equal(workspacePath(project), `/cfg/accounts/workspace/projects/${project}/`);
  assert.equal(workspacePath(undefined), '/cfg/accounts/workspace/');
  assert.equal(workspacePath('../token'), null);
  assert.equal(workspacePath(project.toUpperCase()), null);
});

test('only well-formed, distinct organizations are kept, in the server order', () => {
  assert.deepEqual(organizationsFrom({ organizations: [
    { tenantId: teamA, name: 'Team A' }, { tenantId: 'x', name: 'Bad' }, { tenantId: teamB, name: 'Team B' },
    { tenantId: teamA, name: 'Again' }, { tenantId: teamB.replace('2', '4'), name: 7 },
  ] }), [{ tenantId: teamA, name: 'Team A' }, { tenantId: teamB, name: 'Team B' }]);
  assert.deepEqual(organizationsFrom({}), []);
  assert.deepEqual(organizationsFrom(null), []);
  assert.equal(organizationsFrom({ organizations: [{ tenantId: teamA, name: 'n'.repeat(500) }] })[0].name.length, 120);
});

test('the accounts transport forwards a project workspace read and nothing like it', async t => {
  const origin = productionOrigin;
  process.env.CRM_WEB_STAGE = 'production';
  process.env.CRM_WEB_PUBLIC_ORIGIN = origin;
  const calls = [];
  t.mock.method(globalThis, 'fetch', async url => { calls.push(String(url)); return Response.json({ ok: true }); });
  const get = (operation, query = '') => forwardSignIn(new Request(`${origin}/cfg/accounts/${operation}${query}`,
    { method: 'GET', headers: { Authorization: 'Bearer test' } }), operation);
  assert.equal((await get(`workspace/projects/${project}`)).status, 200);
  for (const bad of [`workspace/projects/${project.toUpperCase()}`, 'workspace/projects/x', `workspace/projects/${project}/x`,
                     `workspace/tenants/${project}`]) {
    assert.equal((await get(bad)).status, 404, bad);
  }
  assert.equal((await get(`workspace/projects/${project}`, '?tenant=x')).status, 404);
  const post = await forwardSignIn(new Request(`${origin}/cfg/accounts/workspace/projects/${project}`, {
    method: 'POST', headers: { origin, 'content-type': 'application/json' }, body: '{}' }), `workspace/projects/${project}`);
  assert.equal(post.status, 404);
  assert.deepEqual(calls.map(url => new URL(url).pathname + new URL(url).search), [`/cfg/accounts/workspace/projects/${project}/`]);
});

test('a named instance requires its Django consumer before selecting an organization', () => {
  for (const answer of [{}, { consumer: null }, { consumer: {} }, { consumer: { id: 'saas' } }]) {
    assert.equal(consumerAgrees('sample-team', answer, true), false);
  }
  assert.equal(consumerAgrees('sample-team', { consumer: { id: 'sample-team' } }, true), true);
});

test('the host opens a workspace only for the consumer Django runs', () => {
  // An older Django says nothing; a core-only Django names none: the profile gives words only.
  assert.equal(consumerAgrees('saas', { tenantId: null }), true);
  assert.equal(consumerAgrees('saas', { consumer: null }), true);
  assert.equal(consumerAgrees('realty', { consumer: { id: 'realty', projectKind: 'real_estate' } }), true);
  // Another consumer, a malformed one, or no host profile to compare: closed.
  assert.equal(consumerAgrees('saas', { consumer: { id: 'realty' } }), false);
  assert.equal(consumerAgrees('saas', { consumer: {} }), false);
  assert.equal(consumerAgrees('saas', { consumer: 'saas' }), false);
  assert.equal(consumerAgrees(null, { consumer: { id: 'saas' } }), false);
});
