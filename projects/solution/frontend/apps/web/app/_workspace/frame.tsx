'use client';

import { BaseApp, PrivateLayout, type BaseAppProps, type SidebarConfig } from '@djangocfg/layouts';
import { peekSavedRedirect, useSession } from '@djangocfg/api/auth';
import { useQueryClient } from '@tanstack/react-query';
import { usePathname } from 'next/navigation';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { crmPaths, savedWorkspacePath } from '../_lib/routes';
import { purgeDeskIdentity } from '../_lib/gateway/desk-query-cache.mjs';
import { purgeDirectoryIdentity } from '../_lib/gateway/directory-query-cache.mjs';
import { purgeSalesIdentity } from '../_lib/gateway/sales-query-cache.mjs';
import { purgeTodayIdentity } from '../_lib/gateway/today-query-cache.mjs';

type HostAuth = Exclude<NonNullable<BaseAppProps['auth']>, false>;

/** Root identity lifetime, inside the ONE BaseApp QueryClient/AuthProvider.
 * The previous auth epoch is purged after logout/rotation, not on every page
 * remount. Keys use a non-secret integer sessionVersion, never accessToken.
 * One old identity is removed without invalidating a new principal's queries.
 */
function CrmReadIdentityFence() {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const client = useQueryClient();
  const previous = useRef<{ principalId: string; sessionVersion: number } | null>(null);
  useEffect(() => {
    const current = isAuthenticated && principalId &&
      Number.isSafeInteger(sessionVersion) && sessionVersion > 0
      ? { principalId, sessionVersion } : null;
    const old = previous.current;
    previous.current = current;
    if (old && (!current || current.principalId !== old.principalId ||
        current.sessionVersion !== old.sessionVersion)) {
      // All read caches share ONE auth epoch but have separate resource keys.
      // Cancel/retire every namespace before old in-flight reads settle.
      void Promise.all([
        purgeDeskIdentity(client, old), purgeDirectoryIdentity(client, old), purgeSalesIdentity(client, old),
        purgeTodayIdentity(client, old),
      ]);
    }
  }, [isAuthenticated, principalId, sessionVersion, client]);
  return null;
}

// Mount once in app/layout.tsx. The host supplies its API origin, sign-in routes and session policy.
export function CrmProviders({ auth, brand, themeStorageKey, children }: {
  auth: HostAuth;
  brand: string;
  themeStorageKey: string;
  children: ReactNode;
}) {
  // Django-CFG consumes the guard's saved route on the first navigation. Keep its
  // fallback in sync during this callback so a second render cannot replace the saved page.
  const pathname = usePathname();
  const [destination, setDestination] = useState(() => {
    if (typeof window === 'undefined' || window.location.pathname !== crmPaths.auth()) return null;
    const params = new URLSearchParams(window.location.search);
    if (params.get('provider') !== 'google' || !params.has('code') || params.has('error')) return null;
    return savedWorkspacePath(peekSavedRedirect());
  });
  useEffect(() => {
    if (destination && pathname !== crmPaths.auth()) setDestination(null);
  }, [destination, pathname]);
  const config = useMemo(() => destination && pathname === crmPaths.auth()
    ? { ...auth, routes: { ...auth.routes, defaultCallback: destination } }
    : auth, [auth, destination, pathname]);
  // CRM has no browser ingest route. Appending /cfg/monitor/ingest/ to the auth root
  // would produce a network-path URL. In a build the hidden DevTools button also
  // intercepts taps on the phone's conversation toolbar. Keep it in development.
  return (
    <BaseApp project={brand} auth={config} devtools={{ ingest: false, button: process.env.NODE_ENV === 'development' }}
      theme={{ defaultTheme: 'system', storageKey: themeStorageKey }}>
      <CrmReadIdentityFence />
      {children}
    </BaseApp>
  );
}

// Mount in app/(private)/layout.tsx. Only include routes admitted for the selected project.
export function CrmPrivateFrame({ brand, projectName, homeHref, groups, children }: {
  brand: string;
  projectName?: string;
  homeHref: string;
  groups: SidebarConfig['groups'];
  children: ReactNode;
}) {
  const pathname = usePathname();
  return (
    <PrivateLayout requireAuth pathname={pathname ?? undefined}
      header={{ title: brand, href: homeHref }}
      sidebar={{ groups, homeHref }}
      topBar={{ title: projectName }}>
      {children}
    </PrivateLayout>
  );
}
