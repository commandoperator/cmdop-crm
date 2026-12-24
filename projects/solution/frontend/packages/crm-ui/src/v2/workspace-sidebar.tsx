import type { MouseEvent, ReactNode } from 'react';
import { Briefcase, Clock, Folder, Inbox, LogOut, Reply, Settings, Users, Video } from 'lucide-react';
import { SourceItem, SourceList, SourceSection } from '@djangocfg/ui-core/components';
import { plainClick } from './plain-click';
import { ProjectSwitcher, type ProjectSwitcherModel } from './project-switcher';
import './styles/index.css';

// The workspace sidebar as pure presentation. It draws the view model
// the web app's `buildSidebar` returns (apps/web/app/_lib/nav/compose.ts, composed from modules and the consumer profile) with ui-core's SourceList, every place a
// real link. No fetching, no routing, no permission logic here: what is not in the model is not drawn.

export type WorkspaceSidebarItem = Readonly<{
  key: string; label: string; icon: string; href: string; current: boolean; count?: string;
}>;
export type WorkspaceSidebarGroup = Readonly<{ key: string; title?: string; items: readonly WorkspaceSidebarItem[] }>;
export type WorkspaceSidebarModel = Readonly<{
  projects?: WorkspaceSidebarItem;
  groups: readonly WorkspaceSidebarGroup[];
  footer: readonly WorkspaceSidebarItem[];
}>;

/** The core's icon keys. A module with its own key passes its glyph through `icons`; an unknown key draws a folder. */
export const workspaceNavIcons: Readonly<Record<string, ReactNode>> = {
  reply: <Reply aria-hidden />, waiting: <Clock aria-hidden />, all: <Inbox aria-hidden />,
  people: <Users aria-hidden />, sales: <Briefcase aria-hidden />, calls: <Video aria-hidden />, settings: <Settings aria-hidden />,
  view: <Folder aria-hidden />,
};

export type WorkspaceSidebarProps = Readonly<{
  /** The workspace's name, on top. */
  workspace: string;
  /** The open project and the person's others. With it the project's name takes the top and "All projects" moves into its menu. */
  switcher?: ProjectSwitcherModel | null;
  model: WorkspaceSidebarModel;
  /** The navigation's accessible name. */
  label?: string;
  /**
   * Client-side navigation for a plain click (the host passes its router's push). A click with a modifier key or the
   * middle button stays the browser's, so open in a new tab works. Without it every place is an ordinary link.
   */
  onNavigate?: (href: string) => void;
  /** Extra glyphs by icon key, for a module's own icons. */
  icons?: Readonly<Record<string, ReactNode>>;
  /** An action that belongs to every page (the assistant), above the pinned places. */
  action?: Readonly<{ label: string; icon: ReactNode; onSelect: () => void }>;
  /** Sign out from any page, last in the menu. */
  onSignOut?: () => void;
  narrow?: 'show' | 'hide';
  className?: string;
}>;

export function WorkspaceSidebar({ workspace, switcher, model, label = 'Sections', onNavigate, icons, action, onSignOut, narrow, className }: WorkspaceSidebarProps) {
  const glyph = (key: string) => icons?.[key] ?? workspaceNavIcons[key] ?? workspaceNavIcons.view;
  // Each link hands a plain click to the host's router; a modifier or middle click stays the browser's (new tab).
  const item = (entry: WorkspaceSidebarItem) => (
    <SourceItem key={entry.key} icon={glyph(entry.icon)} label={entry.label} count={entry.count} current={entry.current}
      href={entry.href} onSelect={onNavigate ? (event: MouseEvent) => {
        if (!plainClick(event)) return;
        event.preventDefault();
        onNavigate(entry.href);
      } : undefined} />
  );
  return (
    <SourceList label={label} narrow={narrow} className={['v2-sidebar', className].filter(Boolean).join(' ')}
      header={switcher ? <ProjectSwitcher model={switcher} onNavigate={onNavigate} /> : <span className="v2-workspace">{workspace}</span>} footerDivider={false} footer={model.footer.length > 0 || action || onSignOut ? <>
        {action ? <SourceItem icon={action.icon} label={action.label} current={false} onSelect={action.onSelect} /> : null}
        {model.footer.map(item)}
        {onSignOut ? <SourceItem icon={<LogOut aria-hidden />} label="Sign out" current={false} onSelect={onSignOut} /> : null}
      </> : undefined}>
      {model.projects && !switcher ? <SourceSection>{item(model.projects)}</SourceSection> : null}
      {model.groups.map((group) => (
        <SourceSection key={group.key} title={group.title}>{group.items.map(item)}</SourceSection>
      ))}
    </SourceList>
  );
}
