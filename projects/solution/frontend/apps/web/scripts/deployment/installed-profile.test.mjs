import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { deploymentProfiles, productionBrand, productionDjango, productionOrigin } from '@reforms-crm/deployment-profiles';
import { webWorkspace } from '../../app/_lib/build-workspace.mjs';
import { forwardSignIn } from '../../app/_lib/sign-in-transport.ts';
import { POST } from '../../app/cfg/accounts/[...operation]/route.ts';
import { developmentWorkspace, resolveWorkspace } from '../../app/_workspace/config.ts';
import { consumerAgrees } from '../../app/_workspace/workspace-organizations.ts';

const { root, replacesProfiles } = webWorkspace(join(import.meta.dirname, '../..'));
const deploy = replacesProfiles ? JSON.parse(readFileSync(join(root, 'crm-instance.json'), 'utf8')).deploy : null;

test('Web uses the installed deployment and rejects a different named consumer', () => {
  assert.ok(Object.keys(deploymentProfiles).length);
  assert.ok(productionBrand.trim());
  if (deploy) {
    assert.equal(productionOrigin, 'https://' + deploy.host);
    assert.equal(productionDjango, 'http://' + deploy.django_service + ':8000');
  } else {
    assert.match(productionOrigin, /^https:\/\/[a-z0-9.-]+$/);
    assert.match(productionDjango, /^http:\/\/[a-z0-9-]+:8000$/);
  }
  process.env.CRM_WEB_STAGE = 'production';
  for (const [key, profile] of Object.entries(deploymentProfiles)) {
    process.env.CRM_WEB_PROFILE = key;
    assert.equal(profile.id, key);
    assert.equal(resolveWorkspace(key).brand, profile.brand);
    assert.equal(developmentWorkspace().brand, productionBrand);
    assert.equal(consumerAgrees(key, { consumer: { id: key } }), true);
    assert.equal(consumerAgrees(key, { consumer: { id: key + '-other' } }), false);
  }
  assert.equal(resolveWorkspace('__proto__'), null);
  assert.equal(resolveWorkspace(undefined), null);
});

test('only the configured production origin can request the Django-CFG workspace', async t => {
  const calls = [];
  t.mock.method(globalThis, 'fetch', async url => {
    calls.push(String(url));
    return Response.json({});
  });
  process.env.CRM_WEB_STAGE = 'production';
  const read = () => forwardSignIn(new Request(productionOrigin + '/cfg/accounts/workspace'), 'workspace');
  process.env.CRM_WEB_PUBLIC_ORIGIN = productionOrigin;
  assert.equal((await read()).status, 200);
  for (const other of ['https://foreign.' + new URL(productionOrigin).host, productionOrigin + '/', '']) {
    process.env.CRM_WEB_PUBLIC_ORIGIN = other;
    assert.equal((await read()).status, 404);
  }
  assert.deepEqual(calls, [productionDjango + '/cfg/accounts/workspace/']);
});

test('Google sign-in forwards only the installed production origin to its own Django', async t => {
  process.env.CRM_WEB_STAGE = 'production';
  process.env.CRM_WEB_PUBLIC_ORIGIN = productionOrigin;
  const calls = [];
  t.mock.method(globalThis, 'fetch', async (url, init) => {
    calls.push([url, init.method, init.headers.get('Origin'), init.body]);
    return Response.json({ ok: true });
  });
  const post = (operation, body, origin = productionOrigin) => POST(new Request(
    productionOrigin + '/cfg/accounts/' + operation, {
      method: 'POST', headers: { origin, 'content-type': 'application/json' }, body,
    },
  ), { params: Promise.resolve({ operation: operation.split('/') }) });
  const steps = [
    ['oauth/google/authorize', '{}'],
    ['oauth/google/callback', JSON.stringify({ code: 'sample', state: 'example' })],
  ];
  for (const [operation, body] of steps) {
    assert.equal((await post(operation, body)).status, 200);
    assert.equal((await post(operation, body, 'https://foreign.' + new URL(productionOrigin).host)).status, 403);
  }
  assert.equal((await post('token', '{}')).status, 404);
  assert.deepEqual(calls, steps.map(([operation, body]) => [
    productionDjango + '/cfg/accounts/' + operation + '/', 'POST', productionOrigin, body,
  ]));
});
