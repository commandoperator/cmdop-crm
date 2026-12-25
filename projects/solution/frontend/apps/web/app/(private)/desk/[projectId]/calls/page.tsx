import { notFound } from 'next/navigation';

import { SignedInCalls } from '../../../../_workspace/calls';
import { developmentWorkspace, workspaceId } from '../../../../_workspace/config';

/** Calls: only where the deployment switched them on. */
export default async function CallsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const projectId = workspaceId((await params).projectId);
  const host = developmentWorkspace();
  if (!projectId || !host || process.env.CRM_WEB_CALLS_HOST !== 'enabled') notFound();
  return <SignedInCalls tenantId={host.tenantId} projectId={projectId} resolveScope={host.resolveScope} brand={host.brand} />;
}
