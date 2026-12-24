import { notFound } from 'next/navigation';

import { developmentWorkspace, workspaceId, queueCursor, type DeskSearch } from '../../../_workspace/config';
import { SignedInProjects } from '../../../_workspace/projects';

export default async function ProjectDeskPage({ params, searchParams }: {
  params: Promise<{ projectId: string }>; searchParams: Promise<DeskSearch>;
}) {
  const projectId = workspaceId((await params).projectId);
  const after = queueCursor(await searchParams);
  if (!projectId || after === null) notFound();
  return <SignedInProjects resolveScope={(process.env.CRM_WEB_STAGE === 'rc' || process.env.CRM_WEB_STAGE === 'production')} tenantId={developmentWorkspace()?.tenantId ?? null} projectId={projectId} after={after}
    sales={process.env.CRM_WEB_SALES_HOST === 'enabled'} />;
}
