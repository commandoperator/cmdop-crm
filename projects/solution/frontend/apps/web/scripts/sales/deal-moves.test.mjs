/** A deal moved, closed, taken back and dated: three fixed paths, four switches (Deploy.deal_moves). */
import assert from 'node:assert/strict';
import test from 'node:test';
import { dealMove } from '../../app/apix/crm/_shared/deal-moves.mjs';
import { undoOf } from '../../app/_workspace/deal-undo.ts';

const tenant = '11111111-1111-4111-8111-111111111111', project = '22222222-2222-4222-8222-222222222222', deal = '44444444-4444-4444-8444-444444444444';
const params = { tenant_id: tenant, project_id: project, deal_id: deal };
const on = { CRM_WEB_PROFILE: 'saas', CRM_WEB_STAGE: 'production', CRM_WEB_TENANT_ID: undefined,
  CRM_WEB_SALES_HOST: 'enabled', CRM_WEB_LEAD_MARKS: 'enabled', CRM_WEB_LEAD_CONVERT: 'enabled', CRM_WEB_DEAL_MOVES: 'enabled' };
const base = { commandId: '66666666-6666-4666-8666-666666666666', expectedVersion: 7 };
const state = { id: deal, name: 'Dakota Reyes', pipeline: 'new', stage: 'won', outcome: 'won', version: 8, nextFollowUpOn: null };
const wishes = { stage: { ...base, stage: 'won', evidence: 'Signed on Friday', confirmFinal: true }, undo: { ...base, evidence: 'x', confirmFinal: false }, day: { ...base, on: null } };

function setup(t, change = {}, answer = state, init) {
  const env = { ...on, ...change }, before = Object.fromEntries(Object.keys(env).map(key => [key, process.env[key]]));
  for (const [key, value] of Object.entries(env)) if (value === undefined) delete process.env[key]; else process.env[key] = value;
  t.after(() => { for (const [key, value] of Object.entries(before)) if (value === undefined) delete process.env[key]; else process.env[key] = value; });
  return t.mock.method(globalThis, 'fetch', async () => Response.json(answer, init));
}
const ask = body => new Request('https://crm.example.test/apix/x', { method: 'POST', body: JSON.stringify(body),
  headers: { Authorization: 'Bearer synthetic.jwt.token', 'Content-Type': 'application/json' } });
const at = kind => (kind === 'undo' ? { ...params, change_id: '15' } : params);

test('each wish has one path and method, and the answer is rebuilt', async t => {
  const fetcher = setup(t, {}, { ...state, privateNotes: 'x' });
  for (const [kind, tail, method] of [['stage', 'stage/', 'POST'], ['undo', 'stage-changes/15/undo/', 'POST'], ['day', 'follow-up/', 'PUT']]) {
    const reply = await dealMove(ask(wishes[kind]), at(kind), kind);
    assert.deepEqual([reply.status, await reply.json()], [200, state], kind);
    const [url, sent] = fetcher.mock.calls.at(-1).arguments;
    assert.equal(new URL(url).pathname, `/apix/crm/tenants/${tenant}/projects/${project}/sales/deals/${deal}/${tail}`);
    assert.deepEqual([sent.method, JSON.parse(sent.body)], [method, wishes[kind]]);
  }
});

test('nothing else is sent', async t => {
  const fetcher = setup(t);
  for (const [kind, change] of [['stage', { confirmFinal: 'yes' }], ['stage', { extra: 1 }], ['stage', { stage: null }], ['day', { on: '30.12.2026' }], ['day', { on: undefined }], ['undo', { evidence: 5 }]])
    assert.equal((await dealMove(ask({ ...wishes[kind], ...change }), at(kind), kind)).status, 400, kind);
  for (const change_id of ['0', '-1', '1/..', '01', '99999999999', undefined, '3000000000'])
    assert.equal((await dealMove(ask(wishes.undo), { ...params, change_id }, 'undo')).status, 404, String(change_id));
  assert.equal(fetcher.mock.callCount(), 0);
});

test('another deal, version, stage or day is no answer', async t => {
  let answer;
  setup(t).mock.mockImplementation(async () => Response.json(answer));
  for (const [kind, change] of [['stage', { id: tenant }], ['stage', { version: 9 }], ['stage', { stage: 'first' }], ['stage', { outcome: 'x' }], ['day', { nextFollowUpOn: '2026-12-30' }]]) {
    answer = { ...state, ...change };
    assert.equal((await dealMove(ask(wishes[kind]), at(kind), kind)).status, 503, JSON.stringify(change));
  }
});

test('a changed deal is said in our words', async t => {
  setup(t, {}, { detail: 'Dakota moved it' }, { status: 409 });
  assert.deepEqual(await (await dealMove(ask(wishes.stage), params, 'stage')).json(), { detail: 'This deal changed. Look at it again.' });
});

for (const key of ['CRM_WEB_SALES_HOST', 'CRM_WEB_LEAD_MARKS', 'CRM_WEB_LEAD_CONVERT', 'CRM_WEB_DEAL_MOVES']) test(`off without ${key}`, async t => {
  const fetcher = setup(t, { [key]: 'true' });
  for (const kind of ['stage', 'undo', 'day']) assert.equal((await dealMove(ask(wishes[kind]), at(kind), kind)).status, 404);
  assert.equal(fetcher.mock.callCount(), 0);
});

test('only the newest move can be taken back, once, by who may', () => {
  const move = (id, fromStage, toStage, reverses = null) => ({ id, fromStage, toStage, evidence: 'x', at: '2026-12-10T01:10:20Z', reverses });
  const yes = () => true;
  const history = [move(3, 'b', 'c'), move(2, 'a', 'b'), move(1, null, 'a')];
  assert.deepEqual(history.map((_, n) => undoOf(history, n, yes)), ['ready', undefined, undefined]);
  assert.equal(undoOf(history, 0, () => false), undefined);
  const back = [move(4, 'c', 'b', 3), ...history];
  assert.deepEqual(back.map((_, n) => undoOf(back, n, yes)), ['ready', 'undone', undefined, undefined]);
});
