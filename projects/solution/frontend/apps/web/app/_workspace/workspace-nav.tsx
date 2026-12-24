'use client';

// The workspace navigation, composed ONCE per host and read through
// hooks. The host (CrmFrame) passes the consumer profile and the installed modules from the server config; the place
// comes from the address; pages never pass sidebar props. Grants: Sales follows its install switch today, as the pages
// did; a per-person read replaces it when the access read reaches the web host.
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useAuth, useSession } from '@djangocfg/api/auth';
import { useLocationProperty, useNavigate } from '@djangocfg/ui-core/hooks';
import { V2LabelsProvider, V2Window, WorkspaceSidebar } from '@reforms-crm/ui';
import { Sparkles } from 'lucide-react';
import dynamic from 'next/dynamic';
import { usePathname, useSearchParams } from 'next/navigation';

import {
  composeNav, navProjectId, withConsumerModules, workspaceNavState, type NavCollections, type NavCount, type NavItem, type NavPlace, type NavRegistry, type SidebarModel,
} from '../_lib/nav/compose.ts';
import { pageLabels } from '../_lib/nav/labels.ts';
import { navModules } from '../_lib/nav/modules.ts';
import { crmPaths } from '../_lib/routes.ts';
import { refreshOnReturn } from './refresh-on-return';
import { useMemberProjects } from './workspace-context';
import { buildSwitcher } from './workspace-projects.ts';
import { requireProfile } from './deployment.ts';
import type { TodayProfile } from './today-view';


export type WorkspaceNav = Readonly<{
  registry: NavRegistry;
  projectId: string | null;
  place: NavPlace | null;
  /** The phone's menu address is open: the window shows the sidebar step. */
  menu: boolean;
  /** Back from a list on the phone: the menu address, so the browser's Back and ours agree. */
  openMenu: () => void;
  /** The sidebar's view model; null outside a project (the project list). */
  model: SidebarModel | null;
  /** Client-side navigation for the sidebar's plain clicks. */
  navigate: (href: string) => void;
  /** A page publishes a module's data collection (Sales pipelines); two or more items expand that view. */
  reportCollection: (key: string, items: readonly NavItem[]) => void;
  /** The Desk publishes its counts here, so every page shows the last known numbers, not blanks. */
  reportCounts: (counts: Readonly<Record<string, NavCount>>) => void;
}>;

// Its chat is large: only a host with the assistant loads it.
const WorkspaceAssistant = dynamic(() => import('./assistant-dock').then(x => x.WorkspaceAssistant), { ssr: false });

const Nav = createContext<WorkspaceNav | null>(null);

// Keep only the selection and a bound for fresh reads across private routes in this tab.
// Do not put project names, permissions or page cursors in history or persistent storage.
export type ProjectPick = { tenantId: string; projectId: string; depth: number };
type PickerState = { selected: ProjectPick | null; remember: (row: ProjectPick | null) => void };
const Picker = createContext<PickerState>({ selected: null, remember: () => {} });
export function useProjectPickerReturn() { return useContext(Picker); }

function PickerScope({ children }: { children: ReactNode }) {
  const [selected, remember] = useState<ProjectPick | null>(null);
  const value = useMemo(() => ({ selected, remember }), [selected]);
  return <Picker.Provider value={value}>{children}</Picker.Provider>;
}

type NavProps = {
  brand: string; profile: TodayProfile; modules: readonly string[]; children: ReactNode;
  /** The organization whose assistant this host serves, or null. */
  assistant?: string | null;
};

export function WorkspaceNavProvider(props: NavProps) {
  const pathname = usePathname() ?? '';
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  // A menu can open without a data read. Drop the previous sidebar and its callbacks before the first render.
  const scope = JSON.stringify([props.profile, navProjectId(pathname), isAuthenticated, principalId, sessionVersion]);
  const session = JSON.stringify([props.profile, isAuthenticated, principalId, sessionVersion]);
  return (
    <PickerScope key={session}>
      <ProjectNavigation key={scope} {...props} pathname={pathname} />
    </PickerScope>
  );
}

// Next's search snapshot can stay on the previous selection after a shallow History
// write. Observe the same URL as Django-CFG, without borrowing another project's
// query while Next is still changing the page. Keep the server snapshot for hydration.
export function useWorkspaceSearch() {
  const pathname = usePathname();
  const initial = useSearchParams()?.toString() ?? '';
  const search = useLocationProperty(
    () => window.location.pathname === pathname ? window.location.search : initial,
    () => initial,
  );
  return useMemo(() => new URLSearchParams(search), [search]);
}

function ProjectNavigation({ brand, profile, modules, assistant = null, children, pathname }: NavProps & { pathname: string }) {
  const search = useWorkspaceSearch().toString();
  const installed = modules.join(',');
  const registry = useMemo(() => {
    const found = requireProfile(profile);
    // The deployment's own sections join the host's modules after the lane check; shipping one installs it.
    const own = withConsumerModules(navModules, found.modules);
    return composeNav(own.modules, found.nav, new Set([...(installed ? installed.split(',') : []), ...own.installed]));
  }, [profile, installed]);
  const labels = useMemo(() => pageLabels(registry), [registry]);
  // An instance can declare a section that needs a host grant. Declaring it never supplies that grant.
  // Sales also follows the person's own right in the open project, once the server has said it.
  const members = useMemberProjects();
  const openId = navProjectId(pathname);
  const opened = members?.projects.find((project) => project.projectId === openId);
  const noSales = opened?.sales === false;
  const grants = useMemo(() => Object.fromEntries(modules.map(id => [id, !(id === 'sales' && noSales)])), [modules, noSales]);
  const [counts, setCounts] = useState<Readonly<Record<string, NavCount>>>({});
  const [collections, setCollections] = useState<NavCollections>({});
  const reportCollection = useCallback((key: string, items: readonly NavItem[]) => {
    setCollections((previous) => JSON.stringify(previous[key] ?? []) === JSON.stringify(items) ? previous : { ...previous, [key]: items });
  }, []);
  const reportCounts = useCallback((next: Readonly<Record<string, NavCount>>) => {
    setCounts((previous) => sameCounts(previous, next) ? previous : next);
  }, []);
  const { navigate: go } = useNavigate();
  const navigate = useCallback((href: string) => go(href), [go]);
  // The menu and other sections have no Inbox observer to renew the last reported counts. The desk does, so there they stay.
  const onDesk = pathname.replace(/\/$/, '') === (openId ? crmPaths.inbox(openId) : null);
  useEffect(() => onDesk ? undefined : refreshOnReturn(() => reportCounts({})), [onDesk, reportCounts]);
  const value = useMemo<WorkspaceNav>(() => {
    const state = workspaceNavState(registry, pathname, search ? `?${search}` : '', grants, counts, collections);
    const openMenu = () => { if (state.projectId) navigate(crmPaths.menu(state.projectId)); };
    return { registry, ...state, navigate, reportCounts, reportCollection, openMenu };
  }, [registry, pathname, search, grants, counts, collections, navigate, reportCounts, reportCollection]);
  // One window and one sidebar around every V2 page, kept across page changes; each page's V2Shell reports
  // its columns. The first frame's columns follow the place, so the server render already has the right grid.
  const [asking, setAsking] = useState(false);
  // The phone's menu is a page without a section of its own: it keeps the one it was opened from, in the same project only.
  const [left, setLeft] = useState<{ project: string | null; place: NavPlace } | null>(null);
  useEffect(() => { if (!value.menu && value.place) setLeft({ project: openId, place: value.place }); }, [value.menu, value.place, openId]);
  const from = value.menu ? (left?.project === openId ? left.place : null) : value.place;
  const switcher = useMemo(() => buildSwitcher(members, openId, from, modules.includes('sales')), [members, openId, from, modules]);
  const { logout } = useAuth();
  const sidebar = value.model ? <WorkspaceSidebar workspace={brand} switcher={switcher} model={value.model} onNavigate={navigate} onSignOut={() => void logout()}
    action={assistant ? { label: 'Assistant', icon: <Sparkles aria-hidden />, onSelect: () => setAsking(true) } : undefined} /> : null;
  return (
    <Nav.Provider value={value}>
      {/* Page words from the same composition as the sidebar; a profile sets a word once. */}
      <V2LabelsProvider labels={labels}>
      <V2Window sidebar={sidebar} layout={!value.projectId ? 'projects'
        : value.place?.area === 'desk' || value.place?.area === 'lists' ? 'mail' : 'records'}
        phoneStep={value.menu ? 'queues' : undefined}>{children}</V2Window>
      </V2LabelsProvider>
      {assistant && value.projectId ? (
        <WorkspaceAssistant tenantId={assistant} projectId={value.projectId} brand={brand} open={asking} onOpen={setAsking} />
      ) : null}
    </Nav.Provider>
  );
}

function sameCounts(left: Readonly<Record<string, NavCount>>, right: Readonly<Record<string, NavCount>>) {
  const keys = Object.keys(right);
  return keys.length === Object.keys(left).length && keys.every((key) => JSON.stringify(left[key]) === JSON.stringify(right[key]));
}

export function useWorkspaceNav(): WorkspaceNav {
  const nav = useContext(Nav);
  if (!nav) throw new Error('useWorkspaceNav outside WorkspaceNavProvider');
  return nav;
}

/** A page's data collection for the sidebar (Sales pipelines); outside the workspace frame it does nothing. */
export function useReportNavCollection(): WorkspaceNav['reportCollection'] {
  return useContext(Nav)?.reportCollection ?? ignore;
}

/** Back from a list on the phone; outside the workspace frame it does nothing. */
export function useOpenMenu(): () => void {
  return useContext(Nav)?.openMenu ?? ignore;
}

/** For a page that may also render outside the workspace frame: reporting counts there does nothing. */
export function useReportNavCounts(): WorkspaceNav['reportCounts'] {
  return useContext(Nav)?.reportCounts ?? ignore;
}
const ignore = () => undefined;

/** Where the person is, for titles, Back and a module's own choice (a pipeline); null outside the workspace. */
export function useWorkspacePlace(): NavPlace | null {
  return useContext(Nav)?.place ?? null;
}
