import { notFound } from 'next/navigation';

import { developmentWorkspace, workspaceId } from '../../../../_workspace/config';
import { SignedInToday } from '../../../../_workspace/today';

/** Off by default. */
export default async function TodayPage({ params }: { params: Promise<{ projectId: string }> }) {
  const projectId = workspaceId((await params).projectId);
  const host = developmentWorkspace();
  // The deployment's own profile: developmentWorkspace() is null for an unknown CRM_WEB_PROFILE.
  if (process.env.CRM_WEB_TODAY_HOST !== 'enabled' || !projectId || !host?.tenantId) notFound();
  const profile = host.profile;
  // Sales is an independent server-only stage admission. An enabled Today
  // page must NEVER imply that the user can open or read a Sales Deal.
  return <SignedInToday tenantId={host.tenantId} projectId={projectId} profile={profile}
    salesEnabled={process.env.CRM_WEB_SALES_HOST === 'enabled'} />;
}
