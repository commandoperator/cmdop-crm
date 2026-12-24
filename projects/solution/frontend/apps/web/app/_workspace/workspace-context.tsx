'use client';

// Who is signed in and what they may open, asked ONCE per account and session for every private page
//. It names and orders places; it opens nothing: each page still asks for its own
// organization and grant (workspace-scope.ts), so an old list can only lead to a refusal.
import { djangoFetch } from '@djangocfg/api';
import { useSession } from '@djangocfg/api/auth';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createContext, useContext, useEffect, useRef, type ReactNode } from 'react';

import { consumerAgrees, workspacePath } from './workspace-organizations.ts';
import { memberProjectsFrom, type MemberProjects } from './workspace-projects.ts';
import { findProfile } from './deployment';
import { useWorkspaceProfile } from './workspace-host';

const root = 'crm-workspace-context';
const Projects = createContext<MemberProjects | null>(null);

/** `enabled`: the host asks Django for the person's organizations. A stage with one fixed organization does not. */
export function WorkspaceContextProvider({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const { isAuthenticated, principalId, sessionVersion } = useSession();
  const profile = useWorkspaceProfile();
  const client = useQueryClient();
  const ask = enabled && isAuthenticated && Boolean(principalId);
  const key = JSON.stringify([ask ? principalId : null, sessionVersion]);
  // The names of one account never outlive its session.
  const previous = useRef(key);
  useEffect(() => {
    if (previous.current === key) return;
    client.removeQueries({ queryKey: [root, previous.current] });
    previous.current = key;
  }, [client, key]);
  const query = useQuery({
    queryKey: [root, key],
    enabled: ask,
    queryFn: async ({ signal }) => {
      const answer = await djangoFetch<unknown>(workspacePath()!, { method: 'GET', cache: 'no-store', signal });
      const agrees = consumerAgrees(profile, answer, findProfile(profile ?? undefined)?.requireNamedConsumer);
      return agrees ? memberProjectsFrom(answer, principalId!) : null;
    },
    staleTime: 60_000, gcTime: 5 * 60_000, retry: false, refetchOnWindowFocus: true, refetchOnReconnect: true,
  });
  // After a refusal the old names go too, not only after an answer.
  return <Projects.Provider value={ask && !query.isError ? query.data ?? null : null}>{children}</Projects.Provider>;
}

/** The person's projects, or null while unknown. */
export function useMemberProjects(): MemberProjects | null {
  return useContext(Projects);
}
