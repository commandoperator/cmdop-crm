import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { guardedSalesReadCore } from '../../app/_workspace/sales-read-guard.ts';
import { createConsumerRead, notAdmittedRead } from '../../app/_workspace/consumer-read.ts';

// The host's read for a shipped page, with fake fence and transport.
const tenantId = '11111111-1111-4111-8111-111111111111';
const projectId = '22222222-2222-4222-8222-222222222222';
const deal = '44444444-4444-4444-8444-444444444444';
const scope = { tenantId, projectId, principalId: 'principal-1' };
const root = `/api/apix/crm/tenants/${tenantId}/projects/${projectId}/ext/office/`;
const signal = () => new AbortController().signal;
const apiError = statusCode => Object.assign(new Error('APIError'), { name: 'APIError', statusCode });

function harness({ body = { ok: 1 }, fail = null, guardFail = null } = {}) {
  const calls = { guard: 0, get: [] };
  const guard = async (s, sig, read) => {
    calls.guard += 1;
    assert.deepEqual(s, scope);
    if (guardFail) throw guardFail;
    return read({ signal: sig });
  };
  const get = async (url) => { calls.get.push(url); if (fail) throw fail; return body; };
  return { calls, read: createConsumerRead({ consumer: 'office', scope, guard, get }) };
}

test('without declared reads the fallback reads nothing', async () => {
  assert.deepEqual(await notAdmittedRead('visits/', signal()), { status: 'unavailable' });
});

test('a page path is read under its own consumer, inside the fence', async () => {
  const { calls, read } = harness({ body: { rows: [] } });
  assert.deepEqual(await read('visits/', signal()), { status: 'ok', body: { rows: [] } });
  assert.deepEqual(await read(`visits/${deal}/`, signal()), { status: 'ok', body: { rows: [] } });
  assert.deepEqual(calls.get, [root + 'visits/', root + `visits/${deal}/`]);
  assert.equal(calls.guard, 2);
});

test('a path the host does not accept reaches nothing', async () => {
  const { calls, read } = harness();
  for (const path of ['', 'visits', '/visits/', '../sales/board/', 'visits/?pipeline=x', 'visits/../x/',
    'Visits/', 'a/b/c/d/e/', 'vis its/', '%2e%2e/', 'https://evil.example/'])
    assert.deepEqual(await read(path, signal()), { status: 'unavailable' }, path);
  assert.equal(calls.get.length, 0);
  assert.equal(calls.guard, 0);
});

test('refusals: 401/403 and no Sales grant are denied, the rest unavailable', async () => {
  for (const [opts, want] of [[{ fail: apiError(403) }, 'denied'], [{ fail: apiError(401) }, 'denied'],
    [{ guardFail: new Error('Sales read not permitted') }, 'denied'], [{ fail: apiError(404) }, 'unavailable'],
    [{ fail: apiError(503) }, 'unavailable'], [{ guardFail: new Error('Sales grant changed during read') }, 'denied']])
    assert.deepEqual(await harness(opts).read('visits/', signal()), { status: want });
});

test('an aborted read publishes nothing', async () => {
  const c = new AbortController();
  const read = createConsumerRead({ consumer: 'office', scope, get: async () => ({ rows: [] }),
    guard: async (_s, sig, r) => { const out = await r({ signal: sig }); c.abort(); return out; } });
  assert.deepEqual(await read('visits/', c.signal), { status: 'unavailable' });
});

test('a bad consumer or scope gets the not-admitted read', async () => {
  const get = async () => assert.fail('must not read');
  const guard = async () => assert.fail('must not guard');
  for (const [consumer, s] of [['Office', scope], ['../x', scope], ['office', { ...scope, tenantId: 'x' }],
    ['office', { ...scope, principalId: '' }]])
    assert.equal(createConsumerRead({ consumer, scope: s, guard, get }), notAdmittedRead);
});

test('the host wires the fence and the server gate', () => {
  const section = readFileSync(new URL('../../app/_workspace/consumer-section.tsx', import.meta.url), 'utf8');
  const page = readFileSync(new URL('../../app/(private)/desk/[projectId]/ext/[module]/[[...rest]]/page.tsx', import.meta.url), 'utf8');
  assert.match(section, /guard: guardedSalesRead, get: crmConsumerRead/);
  assert.match(page, /\?\.reads\) && process\.env\.CRM_WEB_SALES_HOST === 'enabled'/);
});

// The real guard around a page's two reads: the second one meets a scope that changed or went away since the first.
for (const [change, want] of [['grant', 'denied'], ['revision', 'denied'], ['viewer', 'denied'], ['project', 'denied'], ['tenant', 'denied'], ['403', 'denied'], ['503', 'unavailable']]) {
  test(`a read after the scope changed (${change}) is ${want}, whatever the first one got`, async () => {
    let changed = false;
    const deps = {
      sales: async () => ({ read: !(changed && change === 'grant'), change: false, final: false }),
      receipt: async () => ({
        tenantId: changed && change === 'tenant' ? 'another' : tenantId,
        projectId: changed && change === 'project' ? 'another' : projectId,
        viewerId: changed && change === 'viewer' ? 'another' : scope.principalId,
        accessRevision: changed && change === 'revision' ? '2' : '1',
      }),
    };
    const read = createConsumerRead({
      consumer: 'office', scope,
      guard: (s, sig, run) => guardedSalesReadCore(s, sig, run, deps),
      get: async url => {
        if (url === root + 'visits/') return { visits: [] };
        changed = true;
        if (change === '503' || change === '403') throw apiError(Number(change));
        return {};
      },
    });
    assert.deepEqual(await read('visits/', signal()), { status: 'ok', body: { visits: [] } });
    assert.deepEqual(await read(`visits/${deal}/`, signal()), { status: want });
    assert.equal(changed, true);
  });
}
