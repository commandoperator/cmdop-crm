import assert from 'node:assert/strict';
import test from 'node:test';
import { NextRequest } from 'next/server.js';
import { config, proxy } from '../../proxy.ts';

const project = '22222222-2222-4222-8222-222222222222';
const route = `http://crm.example.invalid/desk/${project}/today`;

function withFeature(t, value) {
  const before = process.env.CRM_WEB_TODAY_HOST;
  if (value === undefined) delete process.env.CRM_WEB_TODAY_HOST;
  else process.env.CRM_WEB_TODAY_HOST = value;
  t.after(() => {
    if (before === undefined) delete process.env.CRM_WEB_TODAY_HOST;
    else process.env.CRM_WEB_TODAY_HOST = before;
  });
}

test('one Next 16 proxy covers only the exact Today and Sales page families', () => {
  assert.deepEqual(config.matcher, ['/desk/:projectId/today/:path*', '/desk/:projectId/sales/:path*']);
  assert.ok(config.matcher.every(path => path.includes('/:projectId/') && !path.startsWith('/api')));
});

test('without explicit stage activation, Today returns HTTP 404 before streaming any layout', async t => {
  withFeature(t, undefined);
  const result = proxy(new NextRequest(route));
  assert.equal(result.status, 404);
  assert.equal(result.headers.get('cache-control'), 'private, no-store');
  assert.equal(result.headers.get('content-type'), 'text/plain; charset=utf-8');
  assert.equal(result.headers.get('set-cookie'), null);
  assert.equal(await result.text(), 'Not found.');
});

test('other values never silently turn on the page', async t => {
  withFeature(t, undefined);
  for (const flag of ['0', 'false', '1', 'true', 'ENABLED', ' enabled', '', 'enabled ']) {
    process.env.CRM_WEB_TODAY_HOST = flag;
    const result = proxy(new NextRequest(route));
    assert.equal(result.status, 404, `flag ${JSON.stringify(flag)}`);
  }
});

test('explicitly admitted stage can proceed to page-level session/tenant/project checks', t => {
  withFeature(t, 'enabled');
  const result = proxy(new NextRequest(route));
  assert.equal(result.status, 200);
  assert.equal(result.headers.get('x-middleware-next'), '1');
  assert.equal(result.headers.get('set-cookie'), null);
});
