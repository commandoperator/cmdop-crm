// Pure rules of the project switcher: what of the server's answer is kept, how the
// projects are grouped, and which address of another project continues the section the person is in.
import type { NavPlace } from '../_lib/nav/compose.ts';
import { crmPaths, isCrmUuid } from '../_lib/routes.ts';
import { organizationsFrom } from './workspace-organizations.ts';

export type MemberProject = Readonly<{ projectId: string; tenantId: string; name: string; mail: boolean; sales: boolean }>;
export type MemberProjects = Readonly<{ projects: readonly MemberProject[]; organizations: Readonly<Record<string, string>>; truncated: boolean }>;

/** Null when the answer is not for this account or comes from a server that does not list projects yet. */
export function memberProjectsFrom(answer: unknown, viewerId: string): MemberProjects | null {
  const body = answer as { viewerId?: unknown; projects?: unknown; projectsTruncated?: unknown } | null;
  if (!body || body.viewerId !== viewerId || !Array.isArray(body.projects)) return null;
  const organizations = Object.fromEntries(organizationsFrom(answer).map((row) => [row.tenantId, row.name]));
  const seen = new Set<string>();
  const projects = body.projects.flatMap((item): MemberProject[] => {
    const row = item as Partial<Record<keyof MemberProject, unknown>> | null;
    if (!row || !isCrmUuid(row.projectId) || !isCrmUuid(row.tenantId) || typeof row.name !== 'string') return [];
    if (!(row.tenantId in organizations) || seen.has(row.projectId)) return [];
    seen.add(row.projectId);
    return [{ projectId: row.projectId, tenantId: row.tenantId, name: row.name.slice(0, 160), mail: row.mail === true, sales: row.sales === true }];
  });
  return { projects, organizations, truncated: body.projectsTruncated === true };
}

/** The same section in another project, or the first one that opens there. A record never carries over: it belongs to its project. */
export function switchHref(project: MemberProject, place: NavPlace | null, withSales: boolean): string {
  const id = project.projectId;
  const sales = withSales && project.sales;
  if (place?.area === 'people') return crmPaths.peopleKind(id, place.view === 'company' ? 'company' : 'contact');
  if (place?.area === 'settings') return crmPaths.settings(id);
  if (place?.area === 'sales' && sales) return place.view === 'leads' ? crmPaths.salesLeads(id) : crmPaths.salesPipeline(id);
  if (project.mail) {
    return place?.area === 'desk' && (place.view === 'waiting' || place.view === 'all') ? crmPaths.deskQueue(id, place.view) : crmPaths.inbox(id);
  }
  return sales ? crmPaths.salesLeads(id) : crmPaths.people(id);
}

export type SwitcherGroup = Readonly<{ key: string; title?: string; items: readonly { key: string; name: string; href: string; current: boolean }[] }>;
export type SwitcherModel = Readonly<{ name: string; company?: string; groups: readonly SwitcherGroup[]; all: string }>;

/** The switcher's view model. Null when the open project is not in the list: the menu then stays as it was. */
export function buildSwitcher(found: MemberProjects | null, projectId: string | null, place: NavPlace | null, withSales: boolean): SwitcherModel | null {
  const open = found?.projects.find((project) => project.projectId === projectId);
  if (!found || !open) return null;
  const several = new Set(found.projects.map((project) => project.tenantId)).size > 1;
  const groups = new Map<string, MemberProject[]>();
  for (const project of found.projects) groups.set(project.tenantId, [...(groups.get(project.tenantId) ?? []), project]);
  const label = (project: MemberProject) => project.name || 'Untitled project';
  const company = found.organizations[open.tenantId];
  return {
    name: label(open),
    company: several && company && company !== label(open) ? company : undefined,
    all: crmPaths.projects(),
    groups: [...groups].map(([tenantId, projects]) => ({
      key: tenantId,
      // A company with one project of the same name needs no heading of its own.
      title: several && !(projects.length === 1 && label(projects[0]!) === found.organizations[tenantId]) ? found.organizations[tenantId] || 'Organization' : undefined,
      items: projects.map((project) => ({
        key: project.projectId, name: label(project), current: project === open, href: switchHref(project, place, withSales),
      })),
    })),
  };
}
