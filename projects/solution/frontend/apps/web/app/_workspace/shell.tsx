'use client';

// Every signed-in page shares one profile, one navigation registry and the same auth guard.
import { PrivateLayout } from '@djangocfg/layouts';
import { WorkspaceHostProvider } from './workspace-host';
import { WorkspaceContextProvider } from './workspace-context';
import { WorkspaceNavProvider } from './workspace-nav';
import type { TodayProfile } from './today-view';
import { usePathname } from 'next/navigation';
import type { ReactNode } from 'react';

export function CrmFrame({ brand, profile, modules, assistant, homeHref, projects, children }: {
  brand: string; profile: TodayProfile; modules: readonly string[]; assistant: string | null; homeHref: string;
  /** Ask Django for the person's projects; off in a stage with one fixed organization. */
  projects: boolean; children: ReactNode;
}) {
  const pathname = usePathname() ?? '';
  return (
    <PrivateLayout requireAuth pathname={pathname || undefined} header={{ title: brand, href: homeHref }}
      contentPadding="none">
      {/* The host (brand, profile) wraps every private page: the workspace scope compares the profile with Django's. */}
      <WorkspaceHostProvider value={{ brand, profile }}>
        <WorkspaceContextProvider enabled={projects}>
          <WorkspaceNavProvider brand={brand} profile={profile} modules={modules} assistant={assistant}>
            {children}
          </WorkspaceNavProvider>
        </WorkspaceContextProvider>
      </WorkspaceHostProvider>
    </PrivateLayout>
  );
}
