/** Duplicates of one person: see, review, merge, undo. */
import assert from 'node:assert/strict';
import test from 'node:test';
import { duplicatesPage, mergePeople, mergeReview, readDuplicates, readMergeReview, undoMerge } from '../../app/apix/crm/_shared/duplicates.mjs';

const [tenant, project, person, twin, commandId] = ['1', '2', '3', '4', '5'].map(n => `${n.repeat(8)}-${n.repeat(4)}-4${n.repeat(3)}-8${n.repeat(3)}-${n.repeat(12)}`);
const params = { tenant_id: tenant, project_id: project, kind: 'contact', record_id: person, other_id: twin }, alone = { tenant_id: tenant, project_id: project, kind: 'contact', record_id: person };
const base = `/apix/crm/tenants/${tenant}/projects/${project}/directory/contact/${person}/`;
const ask = body => new Request('https://crm.example.test/apix/x', { method: body ? 'POST' : 'GET', body: body && JSON.stringify(body),
  headers: { Authorization: 'Bearer a.b.c', ...(body ? { 'Content-Type': 'application/json' } : {}) } });
const page = { contactId: person, mayMerge: true, people: [{ id: twin, name: 'Dakota R.', shared: [{ kind: 'email', value: 'dakota@example.test' }] }],
  merges: [{ id: 7, mergedId: twin, mergedName: 'D. Reyes', at: '2026-12-16T09:00:00Z', undo: 'ready' }] };
const one = (id, name) => ({ id, name, emails: ['dakota@example.test'], phones: [], companies: ['Quill'], doNotContact: false });
const review = { survivor: one(person, 'Dakota Reyes'), merged: one(twin, 'Dakota R.'), deals: 1, leads: 0, notes: 2, otherProjects: 0, blocked: 'none' };
function setup(t, answer, init) {
  const before = [process.env.CRM_WEB_STAGE, process.env.CRM_WEB_PROFILE];
  process.env.CRM_WEB_STAGE = 'production'; process.env.CRM_WEB_PROFILE = 'saas';
  t.after(() => { for (const [key, value] of [['CRM_WEB_STAGE', before[0]], ['CRM_WEB_PROFILE', before[1]]]) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json(answer, init));
}

test('both reads are rebuilt for the people asked about', async t => {
  const fetcher = setup(t, { ...page, secret: 1, people: [{ ...page.people[0], version: 4 }] });
  assert.deepEqual(await (await readDuplicates(ask(), alone)).json(), page);
  fetcher.mock.mockImplementation(async () => Response.json({ ...review, survivor: { ...review.survivor, notes: 'x' } }));
  assert.deepEqual(await (await readMergeReview(ask(), params)).json(), review);
  assert.deepEqual(fetcher.mock.calls.map(c => new URL(c.arguments[0]).pathname), [`${base}duplicates/`, `${base}merge/${twin}/`]);
  assert.equal((await readDuplicates(ask(), { ...params, kind: 'company' })).status, 404);
  for (const change of [{ contactId: twin }, { mayMerge: 1 }, { people: [{ ...page.people[0], id: person }] }, { people: [{ ...page.people[0], shared: [] }] }, { merges: [{ ...page.merges[0], undo: 'maybe' }] }])
    assert.equal(duplicatesPage({ ...page, ...change }, person), null, JSON.stringify(change));
  for (const change of [{ survivor: one(twin, 'x') }, { deals: -1 }, { blocked: 'because' }, { merged: { ...review.merged, emails: 'x' } }]) assert.equal(mergeReview({ ...review, ...change }, person, twin), null);
});

test('a merge and its undo name both people in the address', async t => {
  const fetcher = setup(t, { survivorId: person, mergedId: twin, undone: false, steps: 9 });
  assert.deepEqual(await (await mergePeople(ask({ commandId }), params)).json(), { survivorId: person, mergedId: twin, undone: false });
  assert.equal((await undoMerge(ask({ undo: true }), params)).status, 503, 'still merged is no answer');
  assert.deepEqual(fetcher.mock.calls.map(c => new URL(c.arguments[0]).pathname), [`${base}merge/${twin}/`, `${base}merge/${twin}/undo/`]);
  for (const bad of [{}, { commandId: 'x' }, { commandId, survivor: twin }]) assert.equal((await mergePeople(ask(bad), params)).status, 400);
  fetcher.mock.mockImplementation(async () => Response.json({ detail: 'Dakota asked', reason: 'do_not_contact' }, { status: 422 }));
  const refused = await mergePeople(ask({ commandId }), params);
  assert.equal(refused.status, 422);
  assert.doesNotMatch(await refused.text(), /Dakota/);
});
