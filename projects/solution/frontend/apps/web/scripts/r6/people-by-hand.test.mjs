/** People and companies by hand, links, and "do not contact". */
import assert from 'node:assert/strict';
import test from 'node:test';
import { POST as create } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/directory/[kind]/route.ts';
import { POST as mark } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/directory/[kind]/[record_id]/do-not-contact/route.ts';
import { PUT as link } from '../../app/apix/crm/tenants/[tenant_id]/projects/[project_id]/directory/affiliations/[contact_id]/[company_id]/route.ts';

const [tenant, project, person, firm, commandId] = ['1', '2', '3', '4', '5'].map(n => `${n.repeat(8)}-${n.repeat(4)}-4${n.repeat(3)}-8${n.repeat(3)}-${n.repeat(12)}`);
const at = { tenant_id: tenant, project_id: project }, base = `/apix/crm/tenants/${tenant}/projects/${project}/directory/`;
const ask = (body, method = 'POST') => new Request('https://crm.example.test/apix/x', { method, body: JSON.stringify(body), headers: { Authorization: 'Bearer a.b.c', 'Content-Type': 'application/json' } });
function setup(t, answer, init) {
  const before = [process.env.CRM_WEB_STAGE, process.env.CRM_WEB_PROFILE];
  process.env.CRM_WEB_STAGE = 'production'; process.env.CRM_WEB_PROFILE = 'saas';
  t.after(() => { for (const [key, value] of [['CRM_WEB_STAGE', before[0]], ['CRM_WEB_PROFILE', before[1]]]) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json(answer, init));
}
const sent = call => [call.arguments[1].method, new URL(call.arguments[0]).pathname, JSON.parse(call.arguments[1].body)];

test('a record is made from a name and nothing else', async t => {
  const card = { id: person, kind: 'contact', name: 'Dakota', version: 1, projectVersion: 1 }, fetcher = setup(t, { ...card, secret: 1 });
  const params = Promise.resolve({ ...at, kind: 'contact' });
  const done = await create(ask({ commandId, name: 'Dakota' }), { params });
  assert.deepEqual([done.status, await done.json()], [200, card]);
  assert.deepEqual(sent(fetcher.mock.calls[0]), ['POST', base + 'contact/', { commandId, name: 'Dakota' }]);
  for (const bad of [{ name: 'x' }, { commandId, name: 1 }, { commandId, name: 'x', email: 'x@example.test' }]) assert.equal((await create(ask(bad), { params })).status, 400);
  assert.equal((await create(ask({ commandId, name: 'x' }), { params: Promise.resolve({ ...at, kind: 'deal' }) })).status, 404);
  assert.equal(fetcher.mock.callCount(), 1);
});

test('a link names both records in the address and is answered for them alone', async t => {
  const state = { contactId: person, companyId: firm, active: true, relationVersion: 1 }, fetcher = setup(t, state);
  const params = Promise.resolve({ ...at, contact_id: person, company_id: firm }), body = { commandId, active: true, expectedVersion: 0 };
  assert.deepEqual(await (await link(ask(body, 'PUT'), { params })).json(), state);
  assert.deepEqual(sent(fetcher.mock.calls[0]), ['PUT', `${base}affiliations/${person}/${firm}/`, body]);
  assert.equal((await link(ask({ ...body, active: false }, 'PUT'), { params })).status, 503, 'the other state is no answer');
  for (const bad of [{ ...body, expectedVersion: -1 }, { ...body, active: 1 }, { commandId, active: true }]) assert.equal((await link(ask(bad, 'PUT'), { params })).status, 400);
});

test('"do not contact" answers with the card, and a foreign mark has our words', async t => {
  const page = { contactId: person, items: [], doNotContact: true, mayChange: true, mayContactAgain: true }, fetcher = setup(t, page);
  const params = Promise.resolve({ ...at, kind: 'contact', record_id: person });
  assert.deepEqual(await (await mark(ask({ commandId, blocked: true }), { params })).json(), page);
  assert.deepEqual(sent(fetcher.mock.calls[0]), ['POST', `${base}contact/${person}/do-not-contact/`, { commandId, blocked: true }]);
  assert.equal((await mark(ask({ commandId, blocked: false }), { params })).status, 503, 'still blocked is no answer');
  assert.equal((await mark(ask({ commandId, blocked: 'no' }), { params })).status, 400);
  assert.equal((await mark(ask({ commandId, blocked: true }), { params: Promise.resolve({ ...at, kind: 'company', record_id: firm }) })).status, 404);
  fetcher.mock.mockImplementation(async () => Response.json({ detail: 'Dakota asked', reason: 'not_yours' }, { status: 422 }));
  const refused = await mark(ask({ commandId, blocked: false }), { params });
  assert.deepEqual([refused.status, await refused.json()], [422, { detail: 'This mark is not yours to take back.', reason: 'not_yours' }]);
});
