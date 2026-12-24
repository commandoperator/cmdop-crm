import { notFound } from 'next/navigation';
import type { ReactNode } from 'react';

import { developmentWorkspace } from '../_workspace/config';
import { CrmFrame } from '../_workspace/shell';

// CrmFrame guards both the project chooser and the selected workspace.
export default function PrivateRouteLayout({ children }: { children: ReactNode }) {
  const host = developmentWorkspace();
  if (!host) notFound();
  // The stages where Django resolves the person's organizations; the others have one fixed organization.
  const projects = process.env.CRM_WEB_STAGE === 'rc' || process.env.CRM_WEB_STAGE === 'production';
  return <CrmFrame brand={host.brand} profile={host.profile} modules={host.modules} assistant={host.assistant} homeHref="/desk"
    projects={projects}>{children}</CrmFrame>;
}
