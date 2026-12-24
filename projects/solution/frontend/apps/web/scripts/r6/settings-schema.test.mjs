import assert from 'node:assert/strict';
import test from 'node:test';
import { compileReviewedBrowserPolicy, reviewedOperationDigest } from '@djangocfg/nextjs/api-proxy';
import { approvedSha256, reviewedOperations } from '../../app/_lib/gateway/reviewed-operations.ts';
import { projectSettingsRead } from '../../app/_lib/gateway/settings-read-projection.mjs';
import { readSettingsSchema, settingsSchema } from '../../app/_workspace/settings-schema.ts';

const scope = {
  tenantId: '11111111-1111-4111-8111-111111111111',
  projectId: '22222222-2222-4222-8222-222222222222',
  viewerId: '17',
};
const stage = (key, name) => ({ key, name, weight: 30, ownerOnly: false, outcome: 'open', archived: false, deals: 2 });
const change = (id, subject, key, changes) => ({
  id, subject, key, changes, who: 'The configuration file', by: 'configuration',
  at: '2026-12-20T01:44:00.123456+07:00', created: false, undone: false,
});
const sample = () => ({ ...scope, schema: {
  pipelines: [
    { key: 'buyers', name: 'Buyers', stages: [stage('new', 'New lead'), stage('offer', 'Offer')] },
    { key: 'sellers', name: 'Sellers', stages: [stage('new', 'New listing')] },
  ],
  choices: [
    { field: 'area', key: 'north', label: 'North', enabled: true },
    { field: 'area', key: 'east', label: 'East', enabled: false },
    { field: 'budget_band', key: 'north', label: 'Upper band', enabled: true },
  ],
  brands: [{ key: 'agency', name: 'Island Realty' }],
  sources: [{ key: 'listings', name: 'Listings', brand: 'agency', sender: 'brand', replies: 'draft',
    enabled: true, autopilot: false, excludedMarkets: ['Example'], pipelineKey: 'buyers' }],
  changes: [
    change(5, 'source', 'listings', { replies: ['none', 'draft'], sender: ['arrived', 'brand'] }),
    { ...change(4, 'brand', 'agency', { name: [null, 'Island Realty'] }), created: true },
    { ...change(3, 'choice', 'area/north', { enabled: [false, true] }), by: 'person', who: 'Lee', undone: true },
    change(2, 'pipeline', 'buyers', { order: [['offer', 'new'], ['new', 'offer']] }),
    change(1, 'stage', 'sellers/new', { owner_only: [false, true], weight: [0, 30] }),
  ],
} });

test('groups the scoped read into Settings fields, preserving ordered options and disabled rows', () => {
  const data = projectSettingsRead(sample(), scope);
  const original = structuredClone(data);
  const result = settingsSchema(data, scope);
  assert.equal(result.state, 'ready');
  assert.deepEqual(result.fields, [
    { field: 'budget_band', label: 'Budget band', choices: [{ key: 'north', label: 'Upper band', enabled: true }] },
    { field: 'area', label: 'Area', choices: [
      { key: 'north', label: 'North', enabled: true }, { key: 'east', label: 'East', enabled: false },
    ] },
    { field: 'product', label: 'Product', choices: [] },
  ]);
  for (const key of ['pipelines', 'brands', 'sources']) assert.deepEqual(result[key], data.schema[key]);
  assert.deepEqual(data, original);
});

test('names all five subjects, resolves stage order inside the right pipeline and renders exact UTC times', () => {
  const { changes } = settingsSchema(sample(), scope);
  assert.deepEqual(changes.map(row => row.subject), [
    'Lead source Listings', 'Brand Island Realty added', 'Area choice North', 'Pipeline Buyers', 'Stage New listing (Sellers)',
  ]);
  assert.deepEqual(changes[0], {
    id: '5', subject: 'Lead source Listings', when: '2026-12-19 18:44 UTC', actor: 'agent',
    who: 'The configuration file', undone: false, changes: [
      { field: 'Reply from', from: 'Receiving mailbox', to: 'Brand mailbox' },
      { field: 'Handling', from: 'Intake only', to: 'Draft reply' },
    ],
  });
  assert.deepEqual(changes[1].changes, [{ field: 'Name', from: '', to: 'Island Realty' }]);
  assert.equal(changes[2].actor, 'person');
  assert.equal(changes[2].who, 'Lee');
  assert.equal(changes[2].undone, true);
  assert.deepEqual(changes[3].changes, [{ field: 'Stage order', from: 'Offer → New lead', to: 'New lead → Offer' }]);
  assert.deepEqual(changes[4].changes, [
    { field: 'Forecast weight', from: '0%', to: '30%' }, { field: 'Owner only', from: 'No', to: 'Yes' },
  ]);
});

test('keeps hidden-only history without instructions, addresses, raw actor identifiers or unavailable keys', () => {
  const raw = sample();
  raw.schema.brands[0].sendingAddress = 'private@example.invalid';
  Object.assign(raw.schema.sources[0], { bcc: 'private@example.invalid', replyStandard: 'private text' });
  raw.schema.changes = [
    { ...change(2, 'source', 'listings', { bcc: ['private', 'private'], reply_standard: ['private', 'private'] }),
      who: 'private@example.invalid', by: 'person', actorId: 'private' },
    { ...change(1, 'pipeline', 'private', { order: [['private'], []] }), by: 'service', who: 'Intake service' },
  ];
  const result = settingsSchema(raw, scope);
  assert.doesNotMatch(JSON.stringify(result), /private|actorId|@|viewerId|tenantId|projectId/);
  assert.deepEqual(result.changes[0], {
    id: '2', when: '2026-12-19 18:44 UTC', subject: 'Lead source Listings',
    actor: 'person', who: 'Team member', undone: false, changes: [],
  });
  assert.equal(result.changes[1].subject, 'Pipeline');
  assert.equal(result.changes[1].changes[0].from, 'Unavailable stage');
  assert.equal(result.changes[1].who, 'Intake service');
  assert.equal(result.changes[1].actor, 'service');
});

test('invalid reads and stale tenant, project or viewer cannot populate any pane', () => {
  const raw = sample();
  const unavailable = { state: 'unavailable' };
  const projected = projectSettingsRead(raw, scope);
  for (const key of Object.keys(scope)) {
    assert.deepEqual(settingsSchema(projected, { ...scope, [key]: '33333333-3333-4333-8333-333333333333' }), unavailable);
  }
  assert.deepEqual(settingsSchema(null, scope), unavailable);
  assert.deepEqual(settingsSchema(raw.schema, scope), unavailable);
  raw.schema.changes[0].at = 'yesterday';
  assert.deepEqual(settingsSchema(raw, scope), unavailable);
});

const workspace = { tenantId: scope.tenantId, projectId: scope.projectId, principalId: scope.viewerId };
const receipt = { ...scope, accessRevision: 'r1' };
const grant = { read: true, change: false, final: false };

function reader(overrides = {}) {
  const calls = [];
  const controller = new AbortController();
  const { signal } = controller;
  const reads = {};
  for (const [method, result] of Object.entries({ receipt, sales: grant, configuration: sample() })) {
    reads[method] = async (tenant, project, options) => {
      calls.push(method);
      assert.equal(tenant, scope.tenantId);
      assert.equal(project, scope.projectId);
      assert.deepEqual(options, { signal, validation: 'strict', expectedStatus: 200, cache: 'no-store' });
      return overrides[method] ? overrides[method](calls.filter(c => c === method).length, controller) : result;
    };
  }
  return { calls, read: () => readSettingsSchema(workspace, signal, reads) };
}

test('Settings publishes only after both live project and account checks complete', async () => {
  const run = reader();
  assert.deepEqual(await run.read(), settingsSchema(sample(), scope));
  assert.deepEqual(run.calls, ['receipt', 'sales', 'configuration', 'sales', 'receipt']);
  const revoked = reader({ sales: () => ({ ...grant, read: false }) });
  assert.deepEqual(await revoked.read(), { state: 'unavailable' });
  assert.deepEqual(revoked.calls, ['receipt', 'sales']);
});

test('a revoked grant, changed actor or generation, or cancelled read discards all configuration', async () => {
  for (const overrides of [
    { sales: n => n === 1 ? grant : { ...grant, read: false } },
    { receipt: n => n === 1 ? receipt : { ...receipt, viewerId: '18' } },
    { receipt: n => n === 1 ? receipt : { ...receipt, accessRevision: 'r2' } },
    { configuration: () => ({ ...sample(), viewerId: 'other' }) },
    { configuration: (_, controller) => { controller.abort(); return sample(); } },
    { receipt: (n, controller) => { if (n === 2) controller.abort(); return receipt; } },
  ]) {
    assert.deepEqual(await reader(overrides).read(), { state: 'unavailable' });
  }
});

test('the view distinguishes an API refusal from an outage and retains no previous rows', async () => {
  for (const statusCode of [401, 403, 503]) {
    const run = reader({ configuration: () => {
      throw Object.assign(new Error('sensitive diagnostic'), { name: 'APIError', statusCode });
    } });
    assert.deepEqual(await run.read(), { state: statusCode === 503 ? 'unavailable' : 'denied' });
  }
});

test('market names match the Django limit without clipping or coercing nested data', () => {
  const raw = sample();
  const edge = ['🌍'.repeat(120), ...Array(127).fill('Island')];
  raw.schema.sources[0].excludedMarkets = edge;
  assert.deepEqual(settingsSchema(raw, scope).sources[0].excludedMarkets, edge);
  for (const markets of [[...edge, 'Another'], ['🌍'.repeat(121)], ['x'.repeat(121)], ['A\nB'], [' '], [{ hidden: 1 }], 'hidden']) {
    raw.schema.sources[0].excludedMarkets = markets;
    assert.deepEqual(settingsSchema(raw, scope), { state: 'unavailable' });
  }
});

// Reproducible input for an independent review. The deployed policy stays on eight GETs.
test('only the proposed policy admits the exact configuration GET and no query or writes', () => {
  const path = `/api/apix/crm/tenants/${scope.tenantId}/projects/${scope.projectId}/sales/schema/`;
  const current = compileReviewedBrowserPolicy(reviewedOperations, approvedSha256);
  assert.equal(current.admit('GET', path), null);
  const candidate = [...reviewedOperations, {
    operationId: 'crm_workspace_configuration', method: 'GET',
    path: '/apix/crm/tenants/{tenant_id}/projects/{project_id}/sales/schema/',
    pathParameters: {
      project_id: { type: 'string', format: 'uuid' },
      tenant_id: { type: 'string', format: 'uuid' },
    },
    query: {},
  }];
  const proposed = '2f51c2990c8aa982ead6f3dfefd4a507edd210441f822088ff105c86811d130c';
  assert.equal(reviewedOperationDigest(candidate), proposed);
  assert.throws(() => compileReviewedBrowserPolicy(candidate, approvedSha256));
  const policy = compileReviewedBrowserPolicy(candidate, proposed);
  assert.deepEqual(policy.admit('GET', path), {
    operationId: 'crm_workspace_configuration', upstreamPath: path.slice(4), search: '',
  });
  for (const method of ['POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']) {
    assert.equal(policy.admit(method, path), null);
  }
  for (const invalid of [path + '?viewerId=17', path + '?history_limit=1',
    path.replace(scope.tenantId, 'missing'), path.replace(scope.projectId, 'missing')]) {
    assert.equal(policy.admit('GET', invalid), null);
  }
});
