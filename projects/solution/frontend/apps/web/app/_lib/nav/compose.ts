/**
 * The workspace sidebar is COMPOSED from modules, never listed.
 * A module contributes areas and views through this contract; a consumer profile (`frontend/profiles/<consumer>/nav.ts`)
 * picks modules, order and words; the host intersects them with what is installed and the person's grants (
 * a custom section is explicitly registered and separately granted; an inactive extension leaves no trace).
 * Framework-light: no React, router or fetching, so node tests import it directly. Names no consumer.
 */
import type { NavArea, NavModule, NavProfile, NavView } from '../../../../../profiles/nav.ts';
import { CONSUMER_SEGMENT } from '../../../../../profiles/nav.ts';

// The module contract is public (profiles/nav.ts): a consumer's own module is written against it, never against the host.
export type { NavArea, NavMatch, NavModule, NavPlacement, NavProfile, NavView } from '../../../../../profiles/nav.ts';
import { crmNavigation, crmPaths, isCrmUuid } from '../routes.ts';

/** One item of a data collection: a server key and its display word. */
export type NavItem = Readonly<{ id: string; word: string }>;
export type NavCollections = Readonly<Record<string, readonly NavItem[]>>;

export type NavRegistry = Readonly<{ areas: readonly NavArea[]; terms: Readonly<Record<string, string>>; words: Readonly<Record<string, string>> }>;

/** One word source: the profile's word for a key, else the declaring module's default, else the fallback. */
export function navWord(registry: NavRegistry, key: string, fallback: string): string {
  return registry.words[key] ?? registry.terms[key] ?? fallback;
}
function areaGranted(area: NavArea, grants: Readonly<Record<string, boolean>>): boolean {
  return !area.grant || grants[area.grant] === true;
}

export type NavPlace = Readonly<{ area: string; view: string }>;
export type NavCount = Readonly<{ state: 'known' | 'at_least'; value: number }> | Readonly<{ state: 'unknown' }>;

export type SidebarItem = Readonly<{
  key: string; label: string; icon: string; href: string; current: boolean; count?: string;
}>;
export type SidebarGroup = Readonly<{ key: string; title?: string; items: readonly SidebarItem[] }>;
export type SidebarModel = Readonly<{ projects?: SidebarItem; groups: readonly SidebarGroup[]; footer: readonly SidebarItem[] }>;

const probe = '00000000-0000-4000-8000-000000000000';

/**
 * Compose the registry. Refuses: a profile without `core` first, an unknown or repeated module, repeated area or view
 * ids, a profile word for no area or view, and two views claiming one address. A module the profile names but the
 * host has not installed is left out silently: that is an inactive extension, not an error.
 */
export function composeNav(available: readonly NavModule[], profile: NavProfile, installed: ReadonlySet<string>): NavRegistry {
  if (profile.modules[0] !== 'core') throw new Error('A navigation profile starts with the core module.');
  if (new Set(profile.modules).size !== profile.modules.length) throw new Error('A module is named twice.');
  const byId = new Map(available.map((module) => [module.id, module]));
  const left = new Set(profile.without);
  for (const id of left) {
    if (!available.some((module) => module.areas.some((area) => area.id === id))) throw new Error(`Unknown navigation area: ${id}`);
  }
  const areas: NavArea[] = [];
  const terms: Record<string, string> = {};
  for (const id of profile.modules) {
    const module = byId.get(id);
    if (!module) throw new Error(`Unknown navigation module: ${id}`);
    if (id !== 'core' && !installed.has(id)) continue;
    areas.push(...module.areas.filter((area) => !left.has(area.id)));
    Object.assign(terms, module.terms);
  }
  const keys = new Set<string>();
  for (const area of areas) {
    if (keys.has(area.id) || area.views.length === 0 || (area.entry && !area.views.some((view) => view.id === area.entry))) {
      throw new Error(`Invalid navigation area: ${area.id}`);
    }
    keys.add(area.id);
    for (const view of area.views) {
      const key = `${area.id}.${view.id}`;
      if (keys.has(key)) throw new Error(`Repeated navigation view: ${key}`);
      if (view.each && (!safeKey.test(view.each.collection) || !safeKey.test(view.each.param))) {
        throw new Error(`Invalid navigation collection: ${key}`);
      }
      keys.add(key);
    }
  }
  for (const key of Object.keys(terms)) {
    if (keys.has(key) || !safeKey.test(key)) throw new Error(`Invalid navigation term: ${key}`);
  }
  const words = { ...profile.words };
  for (const key of Object.keys(words)) {
    // A word for a module the host has not installed is fine; a word for nothing any module declares is a typo.
    const declared = available.some((module) => Object.hasOwn(module.terms ?? {}, key) || module.areas.some((area) =>
      area.id === key || area.views.some((view) => `${area.id}.${view.id}` === key)));
    if (!declared) throw new Error(`Unknown navigation word: ${key}`);
  }
  const registry: NavRegistry = { areas, terms, words };
  for (const area of areas) {
    for (const view of area.views) {
      const url = new URL(view.href(probe), 'https://crm.invalid');
      const owners = matches(registry, url.pathname, url.search);
      const [owner, ...others] = owners;
      if (!owner || others.length > 0 || owner.area !== area.id || owner.view !== view.id) {
        throw new Error(`The address of ${area.id}.${view.id} is not owned by it alone.`);
      }
    }
  }
  return registry;
}

/** composeNav refuses an area without views, so a composed area always has an entry. */
const entryView = (area: NavArea): NavView => {
  const view = area.views.find((item) => item.id === area.entry) ?? area.views[0];
  if (!view) throw new Error(`Navigation area without views: ${area.id}`);
  return view;
};

const safeKey = /^[a-z][a-z0-9_.-]{0,63}$/;
const safeItem = /^[A-Za-z0-9_-]{1,64}$/;

/** The area's views as shown: a view with `each` and two or more items becomes one view per item. */
export function shownViews(area: NavArea, collections: NavCollections = {}): readonly NavView[] {
  return area.views.flatMap((view): NavView[] => {
    const items = view.each ? collections[view.each.collection] ?? [] : [];
    if (!view.each || items.length < 2) return [view];
    const { param } = view.each;
    for (const item of items) if (!safeItem.test(item.id)) throw new TypeError(`Unsafe navigation item: ${view.each.collection}`);
    return items.map((item, index): NavView => ({
      id: `${view.id}.${item.id}`, word: item.word, icon: view.icon, count: view.count,
      href: (projectId) => {
        const url = new URL(view.href(projectId), 'https://crm.invalid');
        url.searchParams.set(param, item.id);
        return `${url.pathname}${url.search}`;
      },
      match: (rest, query) => view.match(rest, query) && (query.get(param) === item.id || (index === 0 && !query.has(param))),
    }));
  });
}

function matches(registry: NavRegistry, pathname: string, search: string, collections: NavCollections = {}): NavPlace[] {
  const parts = pathname.replace(/\/+$/, '').split('/').filter(Boolean);
  if (parts[0] !== 'desk' || !isCrmUuid(parts[1])) return [];
  const rest = parts.slice(2);
  const query = new URLSearchParams(search);
  return registry.areas.flatMap((area) => shownViews(area, collections)
    .filter((view) => view.match(rest, query))
    .map((view) => ({ area: area.id, view: view.id })));
}

/** The place an address names, or null (outside the workspace, unknown, or claimed by no installed module). */
export function placeFromLocation(registry: NavRegistry, pathname: string, search = '', collections: NavCollections = {}): NavPlace | null {
  const owners = matches(registry, pathname, search, collections);
  const [owner, ...others] = owners;
  return owner && others.length === 0 ? owner : null;
}

export function countText(count: NavCount | undefined): string | undefined {
  if (!count || count.state === 'unknown') return undefined;
  return count.state === 'at_least' ? `${count.value}+` : String(count.value);
}

/** A sum is only as known as its least known part: any unknown makes it unknown, any "at least" makes it "at least". */
export function sumCounts(parts: readonly (NavCount | undefined)[]): NavCount {
  let value = 0;
  let atLeast = false;
  for (const part of parts) {
    if (!part || part.state === 'unknown') return { state: 'unknown' };
    value += part.value;
    atLeast ||= part.state === 'at_least';
  }
  return { state: atLeast ? 'at_least' : 'known', value };
}

export type BuildSidebarInput = Readonly<{
  projectId: string;
  /** A standalone menu must expose every destination without relying on an active page. */
  menu?: boolean;
  /** Hosts with a project picker provide its address outside the project and its modules. */
  projectsHref?: string;
  place: NavPlace | null;
  grants: Readonly<Record<string, boolean>>;
  counts?: Readonly<Record<string, NavCount>>;
  collections?: NavCollections;
}>;

/**
 * The sidebar's view model. An ungranted area is absent, never greyed; groups keep their area's order; closed sections
 * share one untitled group; the open section's views follow as a group headed by its word; footers are pinned.
 */
export function buildSidebar(registry: NavRegistry, { projectId, projectsHref, menu = false, place, grants, counts = {}, collections = {} }: BuildSidebarInput): SidebarModel {
  if (!isCrmUuid(projectId)) throw new TypeError('Invalid project route identifier');
  const word = (key: string, fallback: string) => navWord(registry, key, fallback);
  const shown = registry.areas.filter((area) => areaGranted(area, grants));
  const isOpen = (area: NavArea) => place?.area === area.id;
  const viewItem = (area: NavArea, view: NavView): SidebarItem => ({
    key: `${area.id}:${view.id}`, label: word(`${area.id}.${view.id}`, view.word), icon: view.icon,
    href: view.href(projectId), current: isOpen(area) && place?.view === view.id,
    count: view.count ? countText(counts[view.count]) : undefined,
  });

  const groups: SidebarGroup[] = [];
  const closed: NavArea[] = [];
  const expanded: SidebarGroup[] = [];
  for (const area of shown) {
    if (area.placement === 'footer') continue;
    const views = shownViews(area, collections);
    if (area.placement === 'section' && !isOpen(area) && !(menu && views.length > 1)) {
      closed.push(area);
      continue;
    }
    const group = { key: area.id, title: word(area.id, area.word), items: views.map(view => viewItem(area, view)) };
    if (area.placement === 'group') groups.push(group);
    else expanded.push(group);
  }
  if (closed.length > 0) {
    groups.push({
      key: 'sections',
      items: closed.map((area) => ({
        key: `area:${area.id}`, label: word(area.id, area.word), icon: area.icon,
        href: entryView(area).href(projectId), current: false,
        count: area.count ? countText(sumCounts(area.count.map((key) => counts[key]))) : undefined,
      })),
    });
  }
  groups.push(...expanded);

  const footer = shown.filter((area) => area.placement === 'footer').map((area) => ({
    // A footer area is one place: its word and icon, its first view's address.
    ...viewItem(area, entryView(area)), key: `area:${area.id}`, label: word(area.id, area.word), icon: area.icon,
    current: isOpen(area),
  }));
  // The chooser leaves the project. Every group and footer entry still resolves to a place inside it.
  const projects = projectsHref ? {
    key: 'workspace:projects', label: crmNavigation.projects.label, icon: 'view', href: projectsHref, current: false,
  } : undefined;
  return { projects, groups, footer };
}

export function navProjectId(pathname: string): string | null {
  const candidate = /^\/desk\/([^/?#]+)/.exec(pathname)?.[1];
  return candidate && isCrmUuid(candidate) ? candidate : null;
}

/**
 * The provider's pure part (`_workspace/workspace-nav.tsx`): the address, grants and counts in; the project, the place
 * and the sidebar model out. Outside a project (the project list) there is no model.
 */
export function workspaceNavState(registry: NavRegistry, pathname: string, search: string,
  grants: Readonly<Record<string, boolean>>, counts: Readonly<Record<string, NavCount>>, collections: NavCollections = {}) {
  const projectId = navProjectId(pathname);
  const match = placeFromLocation(registry, pathname, search, collections);
  const place = match && registry.areas.some(area => area.id === match.area && areaGranted(area, grants)) ? match : null;
  // The phone's menu (the sidebar step) is an address of its own, not a place in the sidebar.
  const menu = Boolean(projectId) && /^\/desk\/[^/]+\/menu\/?$/.test(pathname);
  const model = projectId ? buildSidebar(registry, {
    projectId, projectsHref: crmPaths.projects(), menu, place, grants, counts, collections,
  }) : null;
  return { projectId, place, model, menu };
}


const coreIds = (modules: readonly NavModule[]) => new Set(modules.map((module) => module.id));

/**
 * A deployment may ship modules of its own (`DeploymentProfile.modules`): sections the consumer owns,
 * written against the public contract. The host adds them to its own modules after checking that each one stays in its
 * lane: a safe id no host module has, every area separately granted, and every address under
 * `/desk/<project>/ext/<module id>`, so a consumer section can never take a core place or another module's address.
 * A module the deployment ships counts as installed; the profile still decides whether, and where, it shows.
 */
export function withConsumerModules(host: readonly NavModule[], own: readonly NavModule[] = []): Readonly<{
  modules: readonly NavModule[]; installed: ReadonlySet<string>;
}> {
  const taken = coreIds(host);
  const ids = new Set<string>();
  for (const module of own) {
    if (!/^[a-z][a-z0-9-]{1,31}$/.test(module.id) || taken.has(module.id) || ids.has(module.id)) {
      throw new Error(`Invalid consumer module: ${module.id}`);
    }
    ids.add(module.id);
    const lane = `/desk/${probe}/${CONSUMER_SEGMENT}/${module.id}`;
    for (const area of module.areas) {
      if (!area.grant) throw new Error(`A consumer area needs its own grant: ${module.id}.${area.id}`);
      for (const view of area.views) {
        const path = new URL(view.href(probe), 'https://crm.invalid').pathname.replace(/\/+$/, '');
        if (path !== lane && !path.startsWith(`${lane}/`)) {
          throw new Error(`A consumer view lives under its own address: ${module.id}.${area.id}.${view.id}`);
        }
      }
    }
  }
  return { modules: [...host, ...own], installed: ids };
}

/**
 * Which shipped page, if any, the host draws at `/desk/<project>/ext/<module>/…`. Only when the deployment ships
 * both the module and a page for it, and the address is a place of one of that module's own areas in the composed
 * sidebar (so the profile names it, the host installed it and no other module claims the address). Anything else is
 * absent: the host says the section is not available, never a blank page or another module's page.
 */
export function consumerPageFor<P>(own: readonly NavModule[] = [], pages: Readonly<Record<string, P>> = {},
  moduleId: string, place: NavPlace | null): P | null {
  if (!/^[a-z][a-z0-9-]{1,31}$/.test(moduleId) || !Object.hasOwn(pages, moduleId) || !place) return null;
  const module = own.find((item) => item.id === moduleId);
  if (!module || !module.areas.some((area) => area.id === place.area)) return null;
  return pages[moduleId] ?? null;
}
