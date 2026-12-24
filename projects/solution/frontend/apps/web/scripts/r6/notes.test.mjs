/** Notes beside a record: fixed paths, bounded words, an answer rebuilt for the record asked about. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { addNote, changeNote, notesPage, readNotes } from '../../app/apix/crm/_shared/notes.mjs';

const tenant = '11111111-1111-4111-8111-111111111111', project = '22222222-2222-4222-8222-222222222222';
const record = '33333333-3333-4333-8333-333333333333', note = '55555555-5555-4555-8555-555555555555';
const params = { tenant_id: tenant, project_id: project, kind: 'lead', record_id: record };
const item = { id: note, text: 'Rang back', author: 'Dakota Reyes', mine: false, createdAt: '2026-12-16T09:00:00Z' };
const page = { kind: 'lead', recordId: record, items: [item], truncated: false, mayChange: true };
const command = '66666666-6666-4666-8666-666666666666';

function setup(t, answer = page, init) {
  const env = { CRM_WEB_PROFILE: 'saas', CRM_WEB_STAGE: 'production', CRM_WEB_TENANT_ID: undefined };
  const before = Object.fromEntries(Object.keys(env).map(key => [key, process.env[key]]));
  for (const [key, value] of Object.entries(env)) if (value === undefined) delete process.env[key]; else process.env[key] = value;
  t.after(() => { for (const [key, value] of Object.entries(before)) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json(answer, init));
}
const ask = (body, headers = {}) => new Request('https://crm.example.test/apix/x', { method: body ? 'POST' : 'GET', body: body && JSON.stringify(body),
  headers: { Authorization: 'Bearer synthetic.jwt.token', ...(body ? { 'Content-Type': 'application/json' } : {}), ...headers } });
const base = `/apix/crm/tenants/${tenant}/projects/${project}/notes/lead/${record}/`;
const pathOf = call => new URL(call.arguments[0]).pathname;

test('read, add, take off and bring back go to one path each', async t => {
  const fetcher = setup(t, { ...page, items: [{ ...item, email: 'x' }], secret: 1 });
  assert.deepEqual(await (await readNotes(ask(), params)).json(), page);
  assert.deepEqual(await (await addNote(ask({ commandId: command, text: 'Rang back' }), params)).json(), page);
  assert.equal((await changeNote(ask({ present: true }), { ...params, note_id: note })).status, 200);
  assert.equal((await changeNote(ask({ present: false }), { ...params, note_id: note })).status, 503, 'still there is no answer');
  assert.deepEqual(fetcher.mock.calls.map(pathOf), [base, base, `${base}${note}/presence/`, `${base}${note}/presence/`]);
  fetcher.mock.mockImplementation(async () => Response.json({ ...page, items: [] }));
  assert.equal((await changeNote(ask({ present: false }), { ...params, note_id: note })).status, 200);
});

test('nothing else is sent', async t => {
  const fetcher = setup(t);
  for (const body of [{ text: 'x' }, { commandId: command, text: 5 }, { commandId: command, text: 'x'.repeat(4001) }, { commandId: command, text: 'x', kind: 'deal' }])
    assert.equal((await addNote(ask(body), params)).status, 400);
  assert.equal((await changeNote(ask({ present: 'no' }), { ...params, note_id: note })).status, 400);
  for (const change of [{ kind: 'thread' }, { kind: '__proto__' }, { record_id: 'x' }]) {
    assert.equal((await readNotes(ask(), { ...params, ...change })).status, 404);
    assert.equal((await addNote(ask({ commandId: command, text: 'x' }), { ...params, ...change })).status, 404);
  }
  assert.equal((await changeNote(ask({ present: true }), { ...params, note_id: '../x' })).status, 404);
  assert.equal((await addNote(ask({ commandId: command, text: 'x' }, { 'Sec-Fetch-Site': 'cross-site' }), params)).status, 403);
  assert.equal((await readNotes(ask(undefined, { Authorization: '' }), params)).status, 401);
  assert.equal(fetcher.mock.callCount(), 0);
});

test('another record or an odd row is no answer', () => {
  assert.deepEqual(notesPage(page, 'lead', record), page);
  for (const change of [{ kind: 'deal' }, { recordId: note }, { items: [item, item] }, { items: [{ ...item, text: ' ' }] }, { items: [{ ...item, mine: 1 }] },
    { items: [{ ...item, createdAt: 'x' }] }, { mayChange: 'yes' }, { items: Array(101).fill(item) }]) assert.equal(notesPage({ ...page, ...change }, 'lead', record), null);
});
