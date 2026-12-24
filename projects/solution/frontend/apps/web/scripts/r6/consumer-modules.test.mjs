import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { buildSidebar, composeNav, consumerPageFor, placeFromLocation, withConsumerModules, workspaceNavState } from '../../app/_lib/nav/compose.ts';
import { crmRoutePatterns } from '../../app/_lib/routes.ts';
import { navModules } from '../../app/_lib/nav/modules.ts';
import { consumerHref } from '../../../../profiles/nav.ts';
import { coreNav } from '../../../../profiles/core/nav.ts';
import { realtyNav } from '../../../../profiles/realty/nav.ts';
import { saasNav } from '../../../../profiles/saas/nav.ts';
import { navWord } from '../../app/_lib/nav/compose.ts';
import { findProfile, requireProfile } from '../../app/_workspace/deployment.ts';
import { deploymentProfiles } from '../../../../packages/deployment-profiles/src/index.ts';

// A deployment's own sections join the host through the public module contract and stay in their lane.
const project = '11111111-1111-4111-8111-111111111111';
const labels = (model) => [...model.groups.flatMap((group) => group.items), ...model.footer].map((item) => item.label);

const viewings = {
  id: 'viewings',
  areas: [{
    id: 'viewings', word: 'Viewings', icon: 'viewings', placement: 'section', grant: 'realty.viewings',
    views: [{ id: 'upcoming', word: 'Upcoming', icon: 'view', href: (p) => consumerHref(p, 'viewings', 'upcoming'),
      match: (rest) => rest[0] === 'ext' && rest[1] === 'viewings' && rest[2] === 'upcoming' }],
  }],
};
const realtyWithViewings = { modules: ['core', 'sales', 'viewings'] };

test('a shipped module shows only where the profile names it, after the host modules it was given', () => {
  const own = withConsumerModules(navModules, [viewings]);
  assert.deepEqual([...own.installed], ['viewings']);
  const registry = composeNav(own.modules, realtyWithViewings, new Set(['sales', ...own.installed]));
  const model = buildSidebar(registry, { projectId: project, place: null, grants: { sales: true, 'realty.viewings': true } });
  assert.deepEqual(labels(model), ['Needs reply', 'Waiting on them', 'All mail', 'People', 'Sales', 'Viewings', 'Settings']);
  assert.deepEqual(placeFromLocation(registry, `/desk/${project}/ext/viewings/upcoming`), { area: 'viewings', view: 'upcoming' });
  // Not granted: absent, never greyed.
  const denied = buildSidebar(registry, { projectId: project, place: null, grants: { sales: true } });
  assert.ok(!labels(denied).includes('Viewings'));
  // A profile that does not name it: no trace, not even its address.
  const core = composeNav(own.modules, coreNav, own.installed);
  assert.ok(!labels(buildSidebar(core, { projectId: project, place: null, grants: { 'realty.viewings': true } })).includes('Viewings'));
  assert.equal(placeFromLocation(core, `/desk/${project}/ext/viewings/upcoming`), null);
});

test('a consumer module cannot take a host id, skip its grant or leave its own address', () => {
  const area = viewings.areas[0];
  const cases = [
    { ...viewings, id: 'sales' },
    { ...viewings, id: 'Bad id' },
    { ...viewings, areas: [{ ...area, grant: undefined }] },
    { ...viewings, areas: [{ ...area, views: [{ ...area.views[0], href: (p) => `/desk/${p}/sales/leads` }] }] },
    { ...viewings, areas: [{ ...area, views: [{ ...area.views[0], href: (p) => consumerHref(p, 'other', 'x') }] }] },
    { ...viewings, areas: [{ ...area, views: [{ ...area.views[0], href: (p) => `/desk/${p}/ext/viewingsx` }] }] },
  ];
  for (const module of cases) assert.throws(() => withConsumerModules(navModules, [module]));
  assert.throws(() => withConsumerModules(navModules, [viewings, viewings]));
});

test('instance profile lookup admits only a configured deployment, including when there are no extensions', () => {
  for (const id of ['saas', 'realty']) {
    assert.equal(findProfile(id), deploymentProfiles[id]);
    assert.equal(requireProfile(id).pages, undefined);
  }
  for (const id of ['constructor', 'toString', '__proto__', 'missing', '', undefined]) {
    assert.equal(findProfile(id), undefined);
    assert.throws(() => requireProfile(id), /Unsupported CRM profile/);
  }
});

test('consumer addresses are encoded and live under ext', () => {
  assert.equal(consumerHref(project, 'viewings', 'a b'), `/desk/${project}/ext/viewings/a%20b`);
});

test('the core repository ships no consumer section, and core code imports no consumer', () => {
  for (const profile of Object.values(deploymentProfiles)) assert.equal(profile.modules, undefined);
  const roots = ['app/_lib/nav', '../../packages/crm-ui/src', '../../packages/conversations/src', '../../packages/call-room/src'];
  const files = (dir) => readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
  for (const file of roots.flatMap((root) => files(new URL(`../../${root}`, import.meta.url).pathname))) {
    const source = readFileSync(file, 'utf8');
    assert.doesNotMatch(source, /profiles\/(realty|saas)|deployment-profiles|consumers\/|@reforms-crm\/realty|packages\/realty/, file);
  }
});

test('the verticals speak their own words through the same modules', () => {
  const realty = composeNav(navModules, realtyNav, new Set(['sales']));
  const saas = composeNav(navModules, saasNav, new Set(['sales']));
  assert.equal(navWord(realty, 'sales.leads', 'Leads'), 'Inquiries');
  assert.equal(navWord(realty, 'sales.deals', 'Deals'), 'Opportunities');
  assert.equal(navWord(realty, 'sales.deal', 'Deal'), 'Opportunity');
  assert.equal(navWord(saas, 'sales.deal', 'Deal'), 'Deal');
  assert.equal(navWord(saas, 'sales.leads', 'Leads'), 'Leads');
  assert.equal(navWord(saas, 'sales.deals', 'Deals'), 'Deals');
  const model = buildSidebar(realty, { projectId: project, place: { area: 'sales', view: 'leads' }, grants: { sales: true } });
  assert.ok(labels(model).includes('Inquiries'));
});

test('a shipped section needs its grant even when the person follows a direct link', () => {
  const own = withConsumerModules(navModules, [viewings]);
  const registry = composeNav(own.modules, realtyWithViewings, own.installed);
  const state = grants => workspaceNavState(registry, '/desk/' + project + '/ext/viewings/upcoming', '', grants, {});
  for (const grants of [{}, { 'realty.viewings': false }, { sales: true }]) {
    const { model, place } = state(grants);
    assert.ok(!labels(model).includes('Viewings'));
    assert.equal(place, null);
    assert.equal(consumerPageFor([viewings], { viewings: 'Page' }, 'viewings', place), null);
  }
  const { model, place } = state({ 'realty.viewings': true });
  assert.ok(model.groups.some(group => group.title === 'Viewings'));
  assert.equal(consumerPageFor([viewings], { viewings: 'Page' }, 'viewings', place), 'Page');
});

test('the host draws a shipped page only at a place of that module, in a profile that names it', () => {
  const page = 'ViewingsPage';
  const own = withConsumerModules(navModules, [viewings]);
  const named = composeNav(own.modules, realtyWithViewings, new Set(['sales', ...own.installed]));
  const at = (registry) => placeFromLocation(registry, `/desk/${project}/ext/viewings/upcoming`);
  assert.equal(consumerPageFor([viewings], { viewings: page }, 'viewings', at(named)), page);
  // Not named by the profile: no place, no page.
  const unnamed = composeNav(own.modules, coreNav, own.installed);
  assert.equal(consumerPageFor([viewings], { viewings: page }, 'viewings', at(unnamed)), null);
  // No page shipped, a module not shipped, another module's place, a bad id, a prototype key.
  assert.equal(consumerPageFor([viewings], {}, 'viewings', at(named)), null);
  assert.equal(consumerPageFor([], { viewings: page }, 'viewings', at(named)), null);
  assert.equal(consumerPageFor([viewings], { viewings: page }, 'viewings', { area: 'sales', view: 'leads' }), null);
  assert.equal(consumerPageFor([viewings], { viewings: page }, 'Viewings', at(named)), null);
  assert.equal(consumerPageFor([viewings], { viewings: page }, 'constructor', at(named)), null);
  assert.equal(crmRoutePatterns.consumerSection, '/desk/[projectId]/ext/[module]/[[...rest]]');
});
