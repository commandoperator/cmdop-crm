import { notFound } from 'next/navigation';

import { developmentWorkspace, workspaceId } from '../../../../_workspace/config';
import { SignedInPeople } from '../../../../_workspace/people';

export default async function PeoplePage({ params }: { params: Promise<{ projectId: string }> }) {
  const projectId = workspaceId((await params).projectId);
  if (!projectId) notFound();
  const stage = process.env.CRM_WEB_STAGE;
  return <SignedInPeople tenantId={developmentWorkspace()?.tenantId ?? null} projectId={projectId}
    resolveScope={stage === 'rc' || stage === 'production'}
    sales={process.env.CRM_WEB_SALES_HOST === 'enabled'} />;
}
