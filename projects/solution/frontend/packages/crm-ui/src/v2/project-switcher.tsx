import { useState, type MouseEvent } from 'react';
import { Check, ChevronsUpDown, LayoutGrid } from 'lucide-react';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '@djangocfg/ui-core/components';
import { plainClick } from './plain-click';
import './styles/index.css';

// The project's name on top of the menu, and the person's other projects behind it.
// Pure presentation of the web app's `buildSwitcher`: no fetching, no routing, no rights. Every row is a real link.

export type ProjectSwitcherModel = Readonly<{
  name: string;
  /** The company, when the person works in several and its name says more than the project's. */
  company?: string;
  groups: readonly Readonly<{ key: string; title?: string; items: readonly Readonly<{ key: string; name: string; href: string; current: boolean }>[] }>[];
  /** The address of the full list. */
  all: string;
}>;

export function ProjectSwitcher({ model, onNavigate }: { model: ProjectSwitcherModel; onNavigate?: (href: string) => void }) {
  const [open, setOpen] = useState(false);
  const go = (href: string) => (event: MouseEvent) => {
    if (!onNavigate || !plainClick(event)) return;
    // A prevented click no longer closes the menu by itself.
    event.preventDefault();
    setOpen(false);
    onNavigate(href);
  };
  return (
    <DropdownMenu modal={false} open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <button type="button" className="v2-switcher">
          <span className="v2-switcher-names">
            <span className="v2-workspace">{model.name}</span>
            {model.company ? <span className="v2-switcher-company">{' '}{model.company}</span> : null}
          </span>
          <span className="sr-only">{' '}Switch project</span>
          <ChevronsUpDown aria-hidden />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="v2-switcher-menu">
        {model.groups.map((group) => (
          <DropdownMenuGroup key={group.key} aria-label={group.title}>
            {group.title ? <DropdownMenuLabel>{group.title}</DropdownMenuLabel> : null}
            {group.items.map((item) => (
              <DropdownMenuItem key={item.key} asChild>
                <a href={item.href} aria-current={item.current ? 'true' : undefined} onClick={go(item.href)}>
                  <span className="v2-switcher-row">{item.name}</span>
                  {item.current ? <Check aria-hidden /> : null}
                </a>
              </DropdownMenuItem>
            ))}
          </DropdownMenuGroup>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <a href={model.all} onClick={go(model.all)}><LayoutGrid aria-hidden /><span className="v2-switcher-row">All projects</span></a>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
