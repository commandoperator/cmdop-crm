import { notFound } from 'next/navigation';
import { developmentWorkspace, workspaceId } from '../../../../../_workspace/config';
import { leadConvertAdmitted } from '../../../../../apix/crm/_shared/lead-convert.mjs';
import { SignedInSalesLeads } from '../../../../../_workspace/sales';

/** Reads; the marks and the way to a deal need their own server switches. Server-flag and the early Next proxy must BOTH agree. */
export default async function LeadsPage({ params }: { params: Promise<{ projectId: string }> }) {
  const projectId = workspaceId((await params).projectId);
  const host = developmentWorkspace();
  if (process.env.CRM_WEB_SALES_HOST !== 'enabled' || !projectId || !host) notFound();
  return <SignedInSalesLeads tenantId={host.tenantId} resolveScope={host.resolveScope} projectId={projectId}
    marks={process.env.CRM_WEB_LEAD_MARKS === 'enabled'} converts={leadConvertAdmitted()} />;
}
