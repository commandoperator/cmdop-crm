/** All mail beyond the newest page, and a search over it. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { deskMailThreadsKey, deskMoreMailKey } from '../../app/_lib/gateway/desk-query-cache.mjs';
import { readPrivate } from '../../app/apix/crm/_shared/private-read.mjs';
import { POST as searchPeople } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/directory/[kind]/search/route.ts';
import { POST as unmute } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/muted/[muted_id]/route.ts';
import { POST as mute } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/threads/[source_id]/mute/route.ts';
import { POST as searchMail } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/workspace/inbox/threads/search/route.ts';

const tenant = '11111111-1111-4111-8111-111111111111', project = '22222222-2222-4222-8222-222222222222', last = '33333333-3333-4333-8333-333333333333';
const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/`;
const scope = { tenantId: tenant, projectId: project, principalId: 'p', sessionVersion: 1 };

function setup(t, answer) {
  const before = [process.env.CRM_WEB_STAGE, process.env.CRM_WEB_PROFILE];
  process.env.CRM_WEB_STAGE = 'production'; process.env.CRM_WEB_PROFILE = 'saas';
  t.after(() => { for (const [key, value] of [['CRM_WEB_STAGE', before[0]], ['CRM_WEB_PROFILE', before[1]]]) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json(answer));
}
const host = 'https://crm.example.test', at = { tenant_id: tenant, project_id: project };
const post = body => new Request(host + '/apix/x', { method: 'POST', body: JSON.stringify(body), headers: { Authorization: 'Bearer a.b.c', 'Content-Type': 'application/json' } });
const sent = call => [new URL(call.arguments[0]).pathname + new URL(call.arguments[0]).search, JSON.parse(call.arguments[1].body)];

test('an older page has its place in the address, words never do', async t => {
  const fetcher = setup(t, {});
  const ask = query => readPrivate(new Request(host + path + query, { headers: { Authorization: 'Bearer a.b.c' } }), [tenant, project], path, 'Inbox', () => ({ ok: true }), { after: true });
  assert.equal((await ask(`?after=${last}`)).status, 200);
  for (const bad of ['?after=x', `?after=${last}&after=${last}`, '?search=zoe', '?limit=1']) assert.equal((await ask(bad)).status, 400, bad);
  assert.equal(fetcher.mock.callCount(), 1);
});

test('a search over mail or people sends its words in the body', async t => {
  const page = { tenantId: tenant, projectId: project, viewerId: 'p', threads: [], truncated: false };
  const mail = setup(t, page), words = 'zoë 100%';
  const found = await searchMail(post({ search: words, after: last }), { params: Promise.resolve(at) });
  assert.deepEqual([found.status, await found.json()], [200, page]);
  assert.deepEqual(sent(mail.mock.calls[0]), [path + 'search/', { search: words, after: last }]);
  mail.mock.mockImplementation(async () => Response.json({ records: [], nextCursor: null }));
  const people = await searchPeople(post({ search: words, after: null }), { params: Promise.resolve({ ...at, kind: 'contact' }) });
  assert.deepEqual([people.status, await people.json()], [200, { records: [], nextCursor: null }]);
  assert.deepEqual(sent(mail.mock.calls[1]), [`/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/search/`, { search: words, after: null }]);
  for (const bad of [{ search: words }, { search: 5, after: null }, { search: words, after: 'x' }, { search: words, after: null, limit: 9 }])
    assert.equal((await searchMail(post(bad), { params: Promise.resolve(at) })).status, 400, JSON.stringify(bad));
  assert.equal((await searchPeople(post({ search: words, after: null }), { params: Promise.resolve({ ...at, kind: 'deal' }) })).status, 404);
  assert.equal(mail.mock.callCount(), 2);
});

test('muting names a conversation, unmuting a row of Settings; neither sends an address', async t => {
  const fetcher = setup(t, { sourceId: last, muted: true, address: 'x' });
  const params = Promise.resolve({ ...at, source_id: last, muted_id: last });
  const done = await mute(post({ muted: true, sure: false }), { params });
  assert.deepEqual([done.status, await done.json()], [200, { sourceId: last, muted: true }]);
  assert.equal((await mute(post({ muted: false, sure: false }), { params })).status, 503, 'the other state is no answer');
  for (const bad of [{ muted: 'yes', sure: true }, {}, { muted: true }, { muted: true, sure: true, address: 'x@example.test' }]) assert.equal((await mute(post(bad), { params })).status, 400);
  fetcher.mock.mockImplementation(async () => Response.json({ id: last, muted: false }));
  assert.deepEqual(await (await unmute(post({ muted: false }), { params })).json(), { id: last, muted: false });
  assert.deepEqual(fetcher.mock.calls.map(call => sent(call)[0]), [`${path}${last}/mute/`, `${path}${last}/mute/`, path.replace('threads/', `muted/${last}/`)]);
  for (const [reason, status] of [['person', 422], ['lead', 422], ['shared', 422], ['toString', 503]]) {
    fetcher.mock.mockImplementation(async () => Response.json({ detail: 'Dakota', reason }, { status: 422 }));
    const asked = await mute(post({ muted: true, sure: false }), { params });
    assert.equal(asked.status, status);
    assert.doesNotMatch(await asked.text(), /Dakota/);
  }
});

test('a refresh of the list reaches the older pages and the search', () => {
  const list = deskMailThreadsKey(scope), more = deskMoreMailKey(scope, 3, 'zoë');
  assert.deepEqual(more.slice(0, list.length), list);
  for (const bad of [[0, ''], [11, ''], [1.5, ''], [1, null], [1, 'x'.repeat(201)]]) assert.throws(() => deskMoreMailKey(scope, ...bad));
});
