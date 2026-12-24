import assert from 'node:assert/strict';
import test from 'node:test';
import { GET } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/settings/route.ts';

const tenantId = '11111111-1111-4111-8111-111111111111';
const projectId = '22222222-2222-4222-8222-222222222222';
const path = '/apix/crm/tenants/' + tenantId + '/projects/' + projectId + '/workspace/inbox/settings/';
const box = { provider: 'nylas', read: true, send: false, sending: 'open', address: 'shared@example.test' };
const base = { tenantId, projectId, viewerId: 'operator', viewer: { name: null, email: null },
  automatic: 'off', review: 'always', mailboxes: [box], truncated: false, muted: [], mutedTruncated: false };
const quiet = { id: '33333333-3333-4333-8333-333333333333', address: 'offers@example.test', since: '2026-12-16T09:00:00Z' };

async function read(t, response) {
  process.env.CRM_WEB_STAGE = 'production';
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json(response));
  const result = await GET(new Request('https://crm.example.test' + path, { headers: { Authorization: 'Bearer fixture' } }),
    { params: Promise.resolve({ tenant_id: tenantId, project_id: projectId }) });
  assert.equal(fetch.mock.callCount(), 1);
  assert.equal(new URL(fetch.mock.calls[0].arguments[0]).pathname, path);
  fetch.mock.restore();
  assert.match(result.headers.get('cache-control'), /no-store/);
  return result;
}

test('the real Settings GET projects only readable routes, including distinct permissions at one address', async t => {
  const rows = [box, { ...box, send: true }, { ...box, address: null, sending: 'stopped' }];
  const reply = await read(t, { ...base, members: ['hidden'], viewer: { ...base.viewer, private: 'hidden' },
    mailboxes: rows.map(row => ({ ...row, grant: 'hidden', secret: 'hidden' })), muted: [{ ...quiet, actor: 'hidden' }] });
  assert.equal(reply.status, 200);
  assert.deepEqual(await reply.json(), { ...base, mailboxes: rows, muted: [quiet] });
  const full = { ...base, truncated: true, mailboxes: Array(10).fill(box) };
  assert.deepEqual(await (await read(t, full)).json(), full);
});

test('a malformed or unreadable mailbox invalidates the page without leaking any addresses', async t => {
  for (const change of [
    { mailboxes: [box, { ...box, read: false }] },
    { mailboxes: [{ ...box, send: true, sending: 'stopped' }] },
    { mailboxes: [] }, { truncated: true }, { mailboxes: Array(11).fill(box) },
    { projectId: tenantId }, { tenantId: projectId }, { review: 'optional' }, { automatic: 'on' },
    { muted: undefined }, { muted: [{ ...quiet, id: 'x' }] }, { muted: [{ ...quiet, address: '' }] }, { muted: [{ ...quiet, since: 'x' }] },
    { muted: Array(101).fill(quiet) }, { mutedTruncated: 1 },
  ]) {
    const result = await read(t, { ...base, ...change });
    assert.equal(result.status, 503, JSON.stringify(change));
    assert.deepEqual(await result.json(), { detail: 'Settings service unavailable.' });
  }
});
