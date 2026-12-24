'use client';

/**
 * The host's page for a section the deployment ships (`DeploymentProfile.modules` and `.pages`).
 * It draws the shipped page only when `consumerPageFor` finds it at a place of that module's own area; otherwise one
 * quiet answer. The page gets the project, its sub-path, the query and the menu address; it reads nothing else from
 * the host, and every data read it makes is checked by Django as any other.
 */
import { useSearchParams } from 'next/navigation';
import { useMemo, type ComponentType } from 'react';
import { useSession } from '@djangocfg/api/auth';

import type { ConsumerPageProps } from '../../../../profiles/deployment.ts';
import { consumerPageFor } from '../_lib/nav/compose.ts';
import { crmConsumerRead } from '../_lib/gateway/browser-reads';
import { createConsumerRead, notAdmittedRead } from './consumer-read';
import { findProfile } from './deployment.ts';
import { guardedSalesRead } from './sales-session';
import { SectionUnavailable } from './section-unavailable';
import { useWorkspaceHost } from './workspace-host';
import { useWorkspaceNav } from './workspace-nav';

/**
 * `readsAdmitted` comes from the server page: reads declared by the deployment AND the Sales host gate AND a configured
 * tenant. Until then the page reads as unavailable: an honest answer, and no second transport around the gateway.
 */
export function ConsumerSection({ projectId, module, path, tenantId = null, readsAdmitted = false }: {
  projectId: string; module: string; path: readonly string[]; tenantId?: string | null; readsAdmitted?: boolean;
}) {
  const { profile } = useWorkspaceHost();
  const { isAuthenticated, principalId } = useSession();
  const read = useMemo(() => readsAdmitted && isAuthenticated && principalId && tenantId
    ? createConsumerRead({ consumer: profile, scope: { tenantId, projectId, principalId },
        guard: guardedSalesRead, get: crmConsumerRead })
    : notAdmittedRead, [readsAdmitted, isAuthenticated, principalId, tenantId, projectId, profile]);
  const { place, openMenu } = useWorkspaceNav();
  const search = useSearchParams();
  const shipped = findProfile(profile);
  // The package types a page without React (it stays configuration); here it is what it is, a React component.
  const Page = consumerPageFor(shipped?.modules, shipped?.pages, module, place) as ComponentType<ConsumerPageProps> | null;
  if (!Page) return <SectionUnavailable />;
  return <Page projectId={projectId} path={path} query={new URLSearchParams(search?.toString() ?? '')} openMenu={openMenu} read={read} />;
}
