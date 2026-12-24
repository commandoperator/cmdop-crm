'use client';

// The consumer this web host serves (the trusted host selects brand, labels and vocabulary, never
// tenant authority). Set once by `CrmFrame` from the server config; V2 pages read it instead of literals.
import { createContext, useContext } from 'react';
import type { TodayProfile } from './today-view';

export type WorkspaceHost = Readonly<{ brand: string; profile: TodayProfile }>;

const Host = createContext<WorkspaceHost | null>(null);
export const WorkspaceHostProvider = Host.Provider;

export function useWorkspaceHost(): WorkspaceHost {
  const host = useContext(Host);
  if (!host) throw new Error('useWorkspaceHost outside CrmFrame');
  return host;
}

/** The host's profile id, or null outside `CrmFrame` (a check that needs it then has nothing to compare). */
export function useWorkspaceProfile(): string | null {
  return useContext(Host)?.profile ?? null;
}
