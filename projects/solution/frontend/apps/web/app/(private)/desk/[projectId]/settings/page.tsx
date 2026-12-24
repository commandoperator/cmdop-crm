import { notFound } from 'next/navigation';

import { developmentWorkspace, workspaceId } from '../../../../_workspace/config';
import { SignedInSettings } from '../../../../_workspace/settings';

/** V2 Settings: the viewer's own mailboxes, read only. */
export default async function SettingsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const projectId = workspaceId((await params).projectId);
  if (!projectId) notFound();
  const stage = process.env.CRM_WEB_STAGE;
  return <SignedInSettings tenantId={developmentWorkspace()?.tenantId ?? null} projectId={projectId}
    resolveScope={stage === 'rc' || stage === 'production'} sales={process.env.CRM_WEB_SALES_HOST === 'enabled'} />;
}
