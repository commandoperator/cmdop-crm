import { notFound } from 'next/navigation';

import { developmentWorkspace, workspaceId } from '../../../../../../_workspace/config';
import { ConsumerSection } from '../../../../../../_workspace/consumer-section';
import { findProfile } from '../../../../../../_workspace/deployment';

/** A section the deployment ships itself, drawn by the host in the same window. */
export default async function ConsumerSectionPage({ params }: {
  params: Promise<{ projectId: string; module: string; rest?: string[] }>;
}) {
  const { projectId: raw, module, rest = [] } = await params;
  const projectId = workspaceId(raw);
  if (!projectId || !/^[a-z][a-z0-9-]{1,31}$/.test(module) || rest.length > 8) notFound();
  // A shipped page reads only what its deployment declared, behind the same server gate as the Sales pages.
  const workspace = developmentWorkspace();
  const tenantId = workspace?.tenantId ?? null;
  const readsAdmitted = Boolean(findProfile(workspace?.profile)?.reads) && process.env.CRM_WEB_SALES_HOST === 'enabled' && tenantId !== null;
  return <ConsumerSection projectId={projectId} module={module} path={rest} tenantId={tenantId} readsAdmitted={readsAdmitted} />;
}
