import { Button, Item, Link } from '@djangocfg/ui-core/components';
import { ChevronRight, Folder, FolderOpen, LogOut, MailMinus } from 'lucide-react';
import type { ReactNode } from 'react';

import { Pane, PaneScroll } from './columns';

/** Before a project has been chosen there is no project navigation or cached Inbox to show. */
export function ProjectPicker({ children, showHint = true, account, access }: {
  children: ReactNode;
  showHint?: boolean;
  access?: { refused: number; total: number; retry: () => void };
  account?: { email?: string | null; signOut: () => void };
}) {
  const none = access && access.refused >= access.total;
  return (
    <Pane as="div" className="v2-projects">
      <PaneScroll>
        <div className="v2-projects-body">
          <header>
            <h1>Projects</h1>
            {showHint && !none && <p>Choose a project to open.</p>}
          </header>
          {children}
          {access && access.refused > 0 && (
            <div>
              <p role="status">{none ? 'No projects can be shown with your current access.'
                : access.refused === 1 ? 'Projects are unavailable for one organization.'
                : `Projects are unavailable for ${access.refused} organizations.`}</p>
              <Button variant="outline" type="button" onClick={access.retry}>Check access again</Button>
            </div>
          )}
          {account && (
            <footer className="v2-project-account">
              {account.email && <span>Signed in as <bdi>{account.email}</bdi></span>}
              <Button type="button" variant="outline" onClick={account.signOut}>
                <LogOut size={16} aria-hidden="true" /> Sign out
              </Button>
            </footer>
          )}
        </div>
      </PaneScroll>
    </Pane>
  );
}

/** The host supplies a destination: the inbox when this viewer can read it, else another section, named by `opens`. */
export function ProjectRow({ name, href, opens = 'inbox', onOpen }: { name?: string | null; href?: string; opens?: string; onOpen?: () => void }) {
  const Icon = href ? FolderOpen : Folder;
  const content = <>
    <Icon size={24} aria-hidden="true" className="v2-project-icon" />
    <span className="v2-project-name">{name?.trim() || 'Unnamed project'}</span>{' '}
    <span className="v2-project-action">
      {href ? <>Open {opens} <ChevronRight size={16} aria-hidden="true" /></>
        : <><MailMinus size={16} aria-hidden="true" /> Inbox unavailable</>}
    </span>
  </>;
  return (
    <li>
      <Item asChild size="sm" className="v2-project-row grid gap-x-3.5 gap-y-0.5">
        {href ? <Link prefetch={false} href={href} onClick={event => {
          if (!event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey)
            onOpen?.();
        }}>{content}</Link> : <div>{content}</div>}
      </Item>
    </li>
  );
}
