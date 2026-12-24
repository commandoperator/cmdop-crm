/** A lead made a contact and a deal, and taken back: two fixed paths, three switches (Deploy.lead_convert). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { leadAttachment, leadConversion } from '../../app/apix/crm/_shared/lead-convert.mjs';
import { projectSalesRead } from '../../app/_lib/gateway/sales-read-projection.mjs';

const tenant = '11111111-1111-4111-8111-111111111111', project = '22222222-2222-4222-8222-222222222222';
const lead = '33333333-3333-4333-8333-333333333333', deal = '44444444-4444-4444-8444-444444444444';
const params = { tenant_id: tenant, project_id: project, lead_id: lead };
const on = { CRM_WEB_PROFILE: 'saas', CRM_WEB_STAGE: 'production', CRM_WEB_TENANT_ID: undefined,
  CRM_WEB_SALES_HOST: 'enabled', CRM_WEB_LEAD_MARKS: 'enabled', CRM_WEB_LEAD_CONVERT: 'enabled' };
const base = { commandId: '66666666-6666-4666-8666-666666666666', expectedVersion: 7 };
const plan = { ...base, contactId: null, pipeline: 'new-business', evidence: 'Inquiry of 15 Dec', followUpOn: '2026-12-26' };

function setup(t, change = {}, answer = { id: lead, status: 'converted', version: 8, dealId: deal }, init) {
  const env = { ...on, ...change }, before = Object.fromEntries(Object.keys(env).map(key => [key, process.env[key]]));
  for (const [key, value] of Object.entries(env)) if (value === undefined) delete process.env[key]; else process.env[key] = value;
  t.after(() => { for (const [key, value] of Object.entries(before)) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json(answer, init));
}
const ask = (body, headers = {}) => new Request('https://crm.example.test/apix/x', { method: 'POST', body: JSON.stringify(body),
  headers: { Authorization: 'Bearer synthetic.jwt.token', 'Content-Type': 'application/json', ...headers } });

test('a plan reaches Django once, with a new person or a known one', async t => {
  const fetcher = setup(t);
  for (const contactId of [null, deal]) {
    const reply = await leadConversion(ask({ ...plan, contactId }), params, false);
    assert.deepEqual([reply.status, await reply.json()], [200, { id: lead, status: 'converted', version: 8, dealId: deal }]);
  }
  const [url, sent] = fetcher.mock.calls[0].arguments;
  assert.equal(new URL(url).pathname, `/apix/crm/tenants/${tenant}/projects/${project}/sales/leads/${lead}/convert/`);
  assert.deepEqual([fetcher.mock.callCount(), JSON.parse(sent.body)], [2, plan]);
});

test('taking it back has its own path and answer', async t => {
  const fetcher = setup(t, {}, { id: lead, status: 'contacted', version: 8, dealId: null });
  const reply = await leadConversion(ask(base), params, true);
  assert.deepEqual([reply.status, (await reply.json()).status], [200, 'contacted']);
  assert.match(String(fetcher.mock.calls[0].arguments[0]), /\/convert\/undo\/$/);
  assert.equal((await leadConversion(ask(base), params, false)).status, 400, 'a plan needs all its fields');
});

test('another inquiry joins the deal that was asked for, and no other', async t => {
  const fetcher = setup(t), join = { ...base, contactId: project, dealId: deal };
  const reply = await leadAttachment(ask(join), params);
  assert.deepEqual([reply.status, await reply.json()], [200, { id: lead, status: 'converted', version: 8, dealId: deal }]);
  assert.match(String(fetcher.mock.calls[0].arguments[0]), /\/attach\/$/);
  assert.deepEqual(JSON.parse(fetcher.mock.calls[0].arguments[1].body), join);
  for (const body of [base, { ...join, contactId: null }, { ...join, dealId: 'x' }, { ...join, evidence: 'x' }]) assert.equal((await leadAttachment(ask(body), params)).status, 400);
  assert.equal(fetcher.mock.callCount(), 1);
  assert.equal((await leadAttachment(ask({ ...join, dealId: tenant }), params)).status, 503);
});

test('nothing else is sent', async t => {
  const fetcher = setup(t);
  const { contactId, ...without } = plan;
  for (const body of [without, { ...plan, contactId: '' }, { ...plan, extra: 1 }, { ...plan, expectedVersion: '7' }, { ...plan, evidence: 'x'.repeat(4001) }])
    assert.equal((await leadConversion(ask(body), params, false)).status, 400);
  assert.equal((await leadConversion(ask(plan, { 'Sec-Fetch-Site': 'cross-site' }), params, false)).status, 403);
  assert.equal((await leadConversion(ask(plan, { Authorization: '' }), params, false)).status, 401);
  assert.equal((await leadConversion(ask(plan), { ...params, lead_id: 'x' }, false)).status, 404);
  assert.equal(fetcher.mock.callCount(), 0);
});

test('another record, version or state is no answer', async t => {
  let answer;
  setup(t).mock.mockImplementation(async () => Response.json(answer));
  for (const change of [{ id: deal }, { version: 9 }, { dealId: null }, { status: 'new' }]) {
    answer = { id: lead, status: 'converted', version: 8, dealId: deal, ...change };
    assert.equal((await leadConversion(ask(plan), params, false)).status, 503, JSON.stringify(change));
  }
  answer = { id: lead, status: 'converted', version: 8, dealId: deal };
  assert.equal((await leadConversion(ask(base), params, true)).status, 503);
});

test('a refusal comes in our words', async t => {
  setup(t, {}, { detail: 'Dakota has it' }, { status: 409 });
  assert.deepEqual(await (await leadConversion(ask(base), params, true)).json(), { detail: 'Somebody worked on this deal since, or the inquiry changed.' });
});

for (const key of ['CRM_WEB_SALES_HOST', 'CRM_WEB_LEAD_MARKS', 'CRM_WEB_LEAD_CONVERT']) for (const value of [undefined, 'true'])
  test(`off: ${key} ${value}`, async t => {
    const fetcher = setup(t, { [key]: value });
    for (const undo of [false, true]) assert.equal((await leadConversion(ask(undo ? base : plan), params, undo)).status, 404);
    assert.equal((await leadAttachment(ask({ ...base, contactId: project, dealId: deal }), params)).status, 404);
    assert.equal(fetcher.mock.callCount(), 0);
  });

test('the inquiry carries a bounded match and pipelines', () => {
  const read = { lead: { id: lead, name: 'Morgan Lee', status: 'new', receivedAt: '2026-12-08T09:12:00Z', source: '', form: '', intakeEmail: '',
    contactId: null, dealId: null, version: 1 }, intakePhone: '', intakeCompany: '', message: '', adConsent: null, nextStepOn: null, contactChannel: '',
  contactHandle: '', details: {}, replySubject: '', replyText: '', replyAuthor: '', replyPreparedAt: null, doNotContact: false,
  match: { contactId: deal, name: 'Morgan Lee', by: 'email', present: false, openDeal: { id: tenant, name: '', stage: 'Viewing' } }, pipelines: [{ key: 'buyers', name: 'Buyers', firstStage: 'New' }] };
  assert.deepEqual(projectSalesRead('lead', { ...read, match: { ...read.match, email: 'x' } }, lead), read);
  for (const change of [{ pipelines: [read.pipelines[0], read.pipelines[0]] }, { pipelines: [{ key: 'a b', name: 'x', firstStage: 'y' }] }, { match: { ...read.match, name: '' } }, { match: { ...read.match, openDeal: { id: tenant, name: 'x', stage: '' } } }])
    assert.equal(projectSalesRead('lead', { ...read, ...change }, lead), null);
});
