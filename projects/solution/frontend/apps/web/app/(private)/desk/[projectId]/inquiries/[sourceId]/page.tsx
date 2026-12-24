import { notFound } from 'next/navigation';

import { developmentWorkspace, workspaceId, queueCursor, type DeskSearch } from '../../../../../_workspace/config';
import { SignedInProjects } from '../../../../../_workspace/projects';

export default async function InquiryPage({ params, searchParams }: {
  params: Promise<{ projectId: string; sourceId: string }>; searchParams: Promise<DeskSearch>;
}) {
  const ids = await params;
  const projectId = workspaceId(ids.projectId);
  const sourceId = workspaceId(ids.sourceId);
  const after = queueCursor(await searchParams);
  if (!projectId || !sourceId || after === null) notFound();
  return <SignedInProjects tenantId={developmentWorkspace()?.tenantId ?? null} projectId={projectId}
    sourceId={sourceId} after={after} />;
}
