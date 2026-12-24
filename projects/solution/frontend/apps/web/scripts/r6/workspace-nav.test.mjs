import assert from 'node:assert/strict';
import test from 'node:test';
import { buildSidebar, composeNav, placeFromLocation, workspaceNavState } from '../../app/_lib/nav/compose.ts';
import { navModules } from '../../app/_lib/nav/modules.ts';
import { pageLabels } from '../../app/_lib/nav/labels.ts';
import { coreNav as coreProfile } from '../../../../profiles/core/nav.ts';
import { realtyNav } from '../../../../profiles/realty/nav.ts';
import { saasNav } from '../../../../profiles/saas/nav.ts';

// The sidebar is composed from modules and a consumer profile.
// The same suite runs on three compositions, so the core is proved not to assume a consumer or a module.
const project = '11111111-1111-4111-8111-111111111111';
const deal = '22222222-2222-4222-8222-222222222222';
const source = '33333333-3333-4333-8333-333333333333';

// A synthetic consumer module: never a real consumer's section, only proof that one can be registered.
const showings = {
  id: 'showings',
  areas: [{
    id: 'showings', word: 'Showings', icon: 'calendar', placement: 'section', grant: 'showings',
    views: [
      { id: 'upcoming', word: 'Upcoming', icon: 'view', href: (p) => `/desk/${p}/x-showings`,
        match: (rest) => rest.length === 1 && rest[0] === 'x-showings' },
      { id: 'past', word: 'Past', icon: 'view', href: (p) => `/desk/${p}/x-showings?when=past`,
        match: (rest, q) => rest.length === 1 && rest[0] === 'x-showings' && q.get('when') === 'past' },
    ],
  }],
};
// `upcoming` must not also claim `?when=past`; the module says so itself.
showings.areas[0].views[0].match = (rest, q) => rest.length === 1 && rest[0] === 'x-showings' && q.get('when') !== 'past';

const modules = [...navModules, showings];
const compositions = {
  core: composeNav(modules, coreProfile, new Set()),
  sales: composeNav(modules, saasNav, new Set(['sales'])),
  consumer: composeNav(modules, { modules: ['core', 'sales', 'showings'] }, new Set(['sales', 'showings'])),
};
const everyone = { sales: true, showings: true };
const shape = (model) => model.groups.map((group) => [group.title ?? null, group.items.map((item) => item.label)]);
const items = (model) => [...model.groups.flatMap((group) => group.items), ...model.footer];
const current = (model) => items(model).filter((item) => item.current).map((item) => item.key);

test('core only: Desk, People, Settings; no Sales anywhere', () => {
  const model = buildSidebar(compositions.core, { projectId: project, place: null, grants: everyone });
  assert.deepEqual(shape(model), [['Desk', ['Needs reply', 'Waiting on them', 'All mail']], [null, ['People']]]);
  assert.deepEqual(model.footer.map((item) => item.label), ['Settings']);
  // An address of an uninstalled module names no place.
  assert.equal(placeFromLocation(compositions.core, `/desk/${project}/sales/pipeline`), null);
});

test('core + Sales: Sales follows People; its entry opens the pipeline', () => {
  const model = buildSidebar(compositions.sales, { projectId: project, place: { area: 'desk', view: 'reply' }, grants: everyone });
  assert.deepEqual(shape(model)[1], [null, ['People', 'Sales']]);
  assert.equal(items(model).find((item) => item.key === 'area:sales').href, `/desk/${project}/sales/pipeline`);
  assert.deepEqual(current(model), ['desk:reply']);
});

test('a consumer module registers its own area without the core naming it', () => {
  const model = buildSidebar(compositions.consumer, { projectId: project, place: { area: 'showings', view: 'past' }, grants: everyone });
  assert.deepEqual(shape(model).slice(1), [[null, ['People', 'Sales']], ['Showings', ['Upcoming', 'Past']]]);
  assert.deepEqual(current(model), ['showings:past']);
  // Without its grant the area is absent, not greyed, and its address opens nothing in the sidebar.
  const denied = buildSidebar(compositions.consumer, { projectId: project, place: { area: 'showings', view: 'past' }, grants: { sales: true } });
  assert.deepEqual(shape(denied).slice(1), [[null, ['People', 'Sales']]]);
  assert.deepEqual(current(denied), []);
});

test('an open section steps aside and shows its views as a group headed by its word', () => {
  const model = buildSidebar(compositions.sales, { projectId: project, place: { area: 'people', view: 'company' }, grants: everyone });
  assert.deepEqual(shape(model).slice(1), [[null, ['Sales']], ['People', ['Contacts', 'Companies']]]);
  assert.equal(items(model).find((item) => item.key === 'people:company').href, `/desk/${project}/people?kind=company`);
});

test('every place is a real address and names its own place again, in every composition', () => {
  for (const [name, registry] of Object.entries(compositions)) {
    for (const area of registry.areas) {
      for (const view of area.views) {
        const url = new URL(view.href(project), 'https://crm.invalid');
        assert.deepEqual(placeFromLocation(registry, url.pathname, url.search), { area: area.id, view: view.id }, `${name} ${area.id}.${view.id}`);
      }
    }
  }
});

test('addresses the core owns', () => {
  const registry = compositions.sales;
  const cases = [
    [`/desk/${project}`, '', { area: 'desk', view: 'reply' }],
    [`/desk/${project}/`, `?thread=${source}`, { area: 'desk', view: 'reply' }],
    [`/desk/${project}`, '?queue=waiting', { area: 'desk', view: 'waiting' }],
    [`/desk/${project}/inquiries/${source}`, '', { area: 'desk', view: 'reply' }],
    [`/desk/${project}/people`, '', { area: 'people', view: 'contact' }],
    [`/desk/${project}/settings`, '', { area: 'settings', view: 'settings' }],
    [`/desk/${project}/sales/leads`, '', { area: 'sales', view: 'leads' }],
    [`/desk/${project}/sales/deals/${deal}`, '', { area: 'sales', view: 'pipeline' }],
    [`/desk/${project}/today`, '', null],
    ['/desk', '', null],
    ['/desk/not-a-uuid/people', '', null],
    [`/desk/${project}`, '?queue=spam', null],
    [`/desk/${project}/people`, '?kind=robot', null],
    [`/desk/${project}/sales/deals/x`, '', null],
  ];
  for (const [path, search, place] of cases) assert.deepEqual(placeFromLocation(registry, path, search), place, path + search);
});

test('counts: exact, at least, unknown as no number', () => {
  const model = buildSidebar(compositions.core, {
    projectId: project, place: null, grants: {},
    counts: { 'queue.reply': { state: 'known', value: 9 }, 'queue.waiting': { state: 'at_least', value: 50 }, 'queue.all': { state: 'unknown' } },
  });
  assert.deepEqual(model.groups[0].items.map((item) => item.count), ['9', '50+', undefined]);
});

test('profile words replace labels, never the structure; both consumer profiles compose', () => {
  const registry = composeNav(modules, { modules: ['core', 'sales'], words: { sales: 'Opportunities', 'sales.pipeline': 'Board' } }, new Set(['sales']));
  const model = buildSidebar(registry, { projectId: project, place: { area: 'sales', view: 'pipeline' }, grants: everyone });
  assert.deepEqual(shape(model).at(-1), ['Opportunities', ['Leads', 'Board']]);
  for (const profile of [saasNav, realtyNav]) assert.ok(composeNav(navModules, profile, new Set(['sales'])).areas.length >= 4);
});

test('composition refuses mistakes, but an inactive module is simply absent', () => {
  const none = new Set();
  assert.throws(() => composeNav(modules, { modules: ['sales', 'core'] }, none), /starts with the core/);
  assert.throws(() => composeNav(modules, { modules: ['core', 'core'] }, none), /named twice/);
  assert.throws(() => composeNav(modules, { modules: ['core', 'billing'] }, none), /Unknown navigation module/);
  assert.throws(() => composeNav(modules, { modules: ['core'], words: { 'sales.pipline': 'Board' } }, none), /Unknown navigation word/);
  const clash = { id: 'clash', areas: [{ id: 'clash', word: 'Clash', icon: 'view', placement: 'section',
    views: [{ id: 'x', word: 'X', icon: 'view', href: (p) => `/desk/${p}/people`, match: (rest) => rest[0] === 'people' }] }] };
  assert.throws(() => composeNav([...modules, clash], { modules: ['core', 'clash'] }, new Set(['clash'])), /not owned by it alone/);
  assert.throws(() => buildSidebar(compositions.core, { projectId: '../admin', place: null, grants: {} }), TypeError);
  assert.equal(composeNav(modules, saasNav, none).areas.some((area) => area.id === 'sales'), false);
});

test('the provider state: project and place from the address, counts carried to every page', () => {
  const registry = compositions.sales;
  const counts = { 'queue.reply': { state: 'known', value: 9 } };
  const people = workspaceNavState(registry, `/desk/${project}/people`, '?kind=company', { sales: true }, counts);
  assert.equal(people.projectId, project);
  assert.deepEqual(people.place, { area: 'people', view: 'company' });
  // The Desk's last known count stays visible on People.
  assert.equal(people.model.groups[0].items[0].count, '9');
  const list = workspaceNavState(registry, '/desk', '', { sales: true }, counts);
  assert.deepEqual([list.projectId, list.place, list.model], [null, null, null]);
  const forged = workspaceNavState(registry, '/desk/..%2Fadmin/people', '', { sales: true }, counts);
  assert.equal(forged.model, null);
  // Today is in the workspace but no sidebar place: the model is drawn with nothing current.
  const today = workspaceNavState(registry, `/desk/${project}/today`, '', { sales: true }, counts);
  assert.equal(today.place, null);
  assert.equal(items(today.model).some((item) => item.current), false);
});

test('each project sidebar can return to the chooser without carrying thread or project state', () => {
  for (const registry of Object.values(compositions)) {
    for (const step of ['', '/menu', '/people', '/settings']) {
      const { model } = workspaceNavState(registry, '/desk/' + project + step, '?queue=all&thread=' + project, {}, {});
      assert.equal(model.projects.href, '/desk');
      assert.equal(model.projects.label, 'All projects');
      assert.equal(model.projects.current, false);
      assert.equal(model.projects.count, undefined);
      assert.equal(items(model).some(item => item.href === '/desk'), false);
      assert.equal(model.footer.at(-1).label, 'Settings');
    }
  }
});

test('the menu offers each allowed destination even without an active section', () => {
  const path = '/desk/' + project + '/menu';
  const menu = (grants) => workspaceNavState(compositions.consumer, path, '', grants, {}).model;
  const allowed = menu({ showings: true });
  assert.deepEqual(shape(allowed), [
    ['Desk', ['Needs reply', 'Waiting on them', 'All mail']],
    ['People', ['Contacts', 'Companies']],
    ['Showings', ['Upcoming', 'Past']],
  ]);
  const links = items(allowed).map(item => item.href);
  assert.equal(new Set(links).size, links.length);
  assert.ok(links.includes('/desk/' + project + '/people?kind=company'));
  assert.ok(links.includes('/desk/' + project + '/x-showings?when=past'));
  assert.deepEqual(current(allowed), []);
  assert.equal(allowed.footer.at(-1).label, 'Settings');
  assert.deepEqual(shape(menu({})), shape(allowed).slice(0, 2));
  const translated = composeNav(modules, { modules: ['core'], words: { people: 'Clients', 'people.company': 'Offices' } }, new Set());
  assert.deepEqual(shape(workspaceNavState(translated, path, '', {}, {}).model).at(-1), ['Clients', ['Contacts', 'Offices']]);
});

test('the phone menu is an address of the project, not a sidebar place', () => {
  const registry = compositions.sales;
  const menu = workspaceNavState(registry, `/desk/${project}/menu`, '', { sales: true }, {});
  assert.deepEqual([menu.menu, menu.place, menu.projectId], [true, null, project]);
  assert.equal(items(menu.model).some((item) => item.current), false);
  for (const path of [`/desk/${project}`, `/desk/${project}/people`, `/desk/${project}/menu/x`, '/desk/menu']) {
    assert.equal(workspaceNavState(registry, path, '', { sales: true }, {}).menu, false, path);
  }
});

test('a view over a data collection: one entry per item, each an address of its own', () => {
  const registry = compositions.sales;
  const pipelines = { 'sales.pipelines': [{ id: 'sale', word: 'Sale' }, { id: 'rent', word: 'Rent' }] };
  const rent = workspaceNavState(registry, `/desk/${project}/sales/pipeline`, '?pipeline=rent', { sales: true }, {}, pipelines);
  assert.deepEqual(rent.place, { area: 'sales', view: 'pipeline.rent' });
  assert.deepEqual(shape(rent.model).at(-1), ['Sales', ['Leads', 'Sale', 'Rent']]);
  assert.deepEqual(current(rent.model), ['sales:pipeline.rent']);
  const sale = items(rent.model).find((item) => item.key === 'sales:pipeline.sale');
  assert.equal(sale.href, `/desk/${project}/sales/pipeline?pipeline=sale`);
  // The bare address and a deal (whose pipeline the address does not say) belong to the first item.
  assert.deepEqual(placeFromLocation(registry, `/desk/${project}/sales/pipeline`, '', pipelines), { area: 'sales', view: 'pipeline.sale' });
  assert.deepEqual(placeFromLocation(registry, `/desk/${project}/sales/deals/${deal}`, '', pipelines), { area: 'sales', view: 'pipeline.sale' });
  assert.equal(placeFromLocation(registry, `/desk/${project}/sales/pipeline`, '?pipeline=lease', pipelines), null);
  // Fewer than two items, or none reported: one Pipeline entry, as the web host shows today.
  const one = { 'sales.pipelines': [{ id: 'sale', word: 'Sale' }] };
  assert.deepEqual(placeFromLocation(registry, `/desk/${project}/sales/pipeline`, '', one), { area: 'sales', view: 'pipeline' });
  assert.deepEqual(placeFromLocation(registry, `/desk/${project}/sales/pipeline`, ''), { area: 'sales', view: 'pipeline' });
  // Every expanded entry names its own place again; an unsafe item key is refused, never put in an address.
  for (const item of items(rent.model)) {
    const url = new URL(item.href, 'https://crm.invalid');
    assert.ok(placeFromLocation(registry, url.pathname, url.search, pipelines), item.href);
  }
  assert.throws(() => buildSidebar(registry, { projectId: project, place: { area: 'sales', view: 'leads' }, grants: { sales: true },
    collections: { 'sales.pipelines': [{ id: 'a', word: 'A' }, { id: '../x', word: 'X' }] } }), TypeError);
});

test('one word source: a profile word names the sidebar and the pages alike', () => {
  const words = { people: 'Clients', 'desk.reply': 'To answer', 'sales.leads': 'Enquiries', 'sales.deals': 'Opportunities', menu: 'Places' };
  const registry = composeNav(navModules, { modules: ['core', 'sales'], words }, new Set(['sales']));
  const labels = pageLabels(registry);
  assert.equal(labels.sections.people, 'Clients');
  assert.equal(labels.queues.reply, 'To answer');
  assert.equal(labels.terms.leads, 'Enquiries');
  assert.equal(labels.terms.deals, 'Opportunities');
  assert.equal(labels.menu, 'Places');
  // Defaults come from the declaring module; the sidebar reads the same word.
  assert.equal(labels.terms.pipeline, 'Pipeline');
  const model = buildSidebar(registry, { projectId: project, place: { area: 'desk', view: 'reply' }, grants: { sales: true } });
  assert.deepEqual(shape(model)[1], [null, ['Clients', 'Sales']]);
  assert.equal(items(model)[0].label, 'To answer');
  // Without Sales installed its words are absent, so crm-ui keeps its neutral defaults.
  assert.deepEqual(pageLabels(composeNav(navModules, coreProfile, new Set())).terms, {});
  // A term is checked like any word: a typo is refused, a term cannot shadow a place.
  assert.throws(() => composeNav(navModules, { modules: ['core'], words: { 'sales.dael': 'X' } }, new Set()), /Unknown navigation word/);
  const shadow = { id: 'shadow', areas: [], terms: { people: 'People again' } };
  assert.throws(() => composeNav([...navModules, shadow], { modules: ['core', 'shadow'] }, new Set(['shadow'])), /Invalid navigation term/);
});

test('a business without a mailbox leaves the Desk out of its sidebar', () => {
  const registry = composeNav(navModules, { modules: ['core', 'sales'], without: ['desk'], words: { 'desk.reply': 'Inbox' } }, new Set(['sales']));
  assert.deepEqual(registry.areas.map((area) => area.id), ['people', 'settings', 'sales']);
  assert.throws(() => composeNav(navModules, { modules: ['core'], without: ['dsek'] }, new Set()), /Unknown navigation area/);
});
