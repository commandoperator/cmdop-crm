'use client';

import { Button, Link } from '@djangocfg/ui-core';
import type { ReactNode } from 'react';
import { useWorkspaceNav } from './workspace-nav';
import { Pane, PaneScroll, PhoneBack, useV2Labels, V2Shell } from '@reforms-crm/ui';
import { crmPaths } from '../_lib/routes';

// The inquiry list, selected inquiry and optional Today page each occupy a single content pane.
export function ProjectPane({ label, children }: { label: string; children: ReactNode }) {
  const { openMenu } = useWorkspaceNav();
  const { menu } = useV2Labels();
  return (
    <V2Shell layout="table" phoneView="list">
      <Pane className="v2-list" aria-label={label}>
        <div className="px-4 min-[761px]:hidden">
          <PhoneBack onBack={openMenu} label={menu} />
        </div>
        <PaneScroll>
          <div className="mx-auto grid w-full max-w-5xl gap-4 p-4 md:p-6">{children}</div>
        </PaneScroll>
      </Pane>
    </V2Shell>
  );
}

// The phone window shows only the active pane, including while checking or losing access.
/** `leads`: the address of the leads, for a project that may have them without a mailbox. */
export function ProjectAccess({ message, retry, leads }: { message: string; retry?: () => void; leads?: string }) {
  return (
    <V2Shell layout="table" phoneView="list">
      <section className="v2-list v2-pane gap-3 p-6" aria-label="Project access">
        <p role="status">{message}</p>
        {retry && <Button variant="outline" type="button" onClick={retry}>Retry</Button>}
        {leads && <Link prefetch={false} href={leads}>Open leads</Link>}
        <Link prefetch={false} href={crmPaths.projects()}>All projects</Link>
      </section>
    </V2Shell>
  );
}

export function WorkspaceAccess({ checking, failed, denied, retry }: {
  checking: boolean; failed: boolean; denied: boolean; retry: () => void;
}) {
  if (denied) return <ProjectAccess message="Project unavailable." />;
  if (failed) return <ProjectAccess message="Workspace could not be loaded." retry={retry} />;
  return <ProjectAccess message={checking ? 'Checking workspace access…' : 'No workspace available.'} />;
}
