import assert from 'node:assert/strict';
import test from 'node:test';
import { buildSidebar, composeNav, placeFromLocation, sumCounts } from '../../app/_lib/nav/compose.ts';
import { navModules } from '../../app/_lib/nav/modules.ts';
import { realtyNav } from '../../../../profiles/realty/nav.ts';
import { saasNav } from '../../../../profiles/saas/nav.ts';

// The Calls area is a module of its own, installed only where the host switches calls on.
const project = '11111111-1111-4111-8111-111111111111';
const items = (model) => [...model.groups.flatMap((group) => group.items), ...model.footer];
const labels = (model) => items(model).map((item) => item.label);
const known = (value) => ({ state: 'known', value });

test('a deployment without calls has no trace of them', () => {
  for (const profile of [saasNav, realtyNav]) {
    const registry = composeNav(navModules, profile, new Set(['sales']));
    const model = buildSidebar(registry, { projectId: project, place: null, grants: { sales: true, calls: true } });
    assert.ok(!labels(model).includes('Calls'));
    assert.equal(placeFromLocation(registry, `/desk/${project}/calls`), null);
  }
});

test('installed but not granted: absent, never greyed', () => {
  const registry = composeNav(navModules, saasNav, new Set(['sales', 'calls']));
  const model = buildSidebar(registry, { projectId: project, place: null, grants: { sales: true } });
  assert.ok(!labels(model).includes('Calls'));
});

test('installed and granted: one entry after Sales counting live and follow-up; open, its three queues', () => {
  const registry = composeNav(navModules, saasNav, new Set(['sales', 'calls']));
  const counts = { 'calls.live': known(1), 'calls.follow-up': known(2) };
  const closed = buildSidebar(registry, { projectId: project, place: { area: 'desk', view: 'reply' }, grants: { sales: true, calls: true }, counts });
  const entry = items(closed).find((item) => item.key === 'area:calls');
  assert.deepEqual([entry.label, entry.href, entry.count, entry.icon], ['Calls', `/desk/${project}/calls`, '3', 'calls']);
  assert.deepEqual(closed.groups.find((group) => group.key === 'sections').items.map((item) => item.label), ['People', 'Sales', 'Calls']);
  const place = placeFromLocation(registry, `/desk/${project}/calls`, '?queue=follow-up');
  assert.deepEqual(place, { area: 'calls', view: 'follow-up' });
  const open = buildSidebar(registry, { projectId: project, place, grants: { sales: true, calls: true }, counts });
  const group = open.groups.find((item) => item.key === 'calls');
  assert.deepEqual(group.items.map((item) => [item.label, item.count, item.current]),
    [['Live', '1', false], ['Needs follow-up', '2', true], ['All calls', undefined, false]]);
  assert.deepEqual(placeFromLocation(registry, `/desk/${project}/calls`), { area: 'calls', view: 'live' });
  assert.deepEqual(placeFromLocation(registry, `/desk/${project}/calls`, '?queue=all'), { area: 'calls', view: 'all' });
});

test('a profile may rename Calls', () => {
  const registry = composeNav(navModules, { modules: ['core', 'calls'], words: { calls: 'Meetings', 'calls.live': 'Now' } }, new Set(['calls']));
  const model = buildSidebar(registry, { projectId: project, place: { area: 'calls', view: 'live' }, grants: { calls: true } });
  const group = model.groups.find((item) => item.key === 'calls');
  assert.equal(group.title, 'Meetings');
  assert.equal(group.items[0].label, 'Now');
});

test('a summed count is only as known as its parts', () => {
  assert.deepEqual(sumCounts([known(1), known(2)]), known(3));
  assert.deepEqual(sumCounts([known(1), { state: 'at_least', value: 50 }]), { state: 'at_least', value: 51 });
  assert.deepEqual(sumCounts([known(1), { state: 'unknown' }]), { state: 'unknown' });
  assert.deepEqual(sumCounts([known(1), undefined]), { state: 'unknown' });
});

test('the host installs calls only on its own switch', async () => {
  const { installedModules } = await import('../../app/_workspace/config.ts');
  const before = { sales: process.env.CRM_WEB_SALES_HOST, calls: process.env.CRM_WEB_CALLS_HOST };
  try {
    delete process.env.CRM_WEB_SALES_HOST; delete process.env.CRM_WEB_CALLS_HOST;
    assert.deepEqual(installedModules(), []);
    process.env.CRM_WEB_CALLS_HOST = 'true';
    assert.deepEqual(installedModules(), []);
    process.env.CRM_WEB_CALLS_HOST = 'enabled';
    process.env.CRM_WEB_SALES_HOST = 'enabled';
    assert.deepEqual(installedModules(), ['sales', 'calls']);
  } finally {
    for (const [key, value] of [['CRM_WEB_SALES_HOST', before.sales], ['CRM_WEB_CALLS_HOST', before.calls]]) {
      if (value === undefined) delete process.env[key]; else process.env[key] = value;
    }
  }
});
