import { notFound } from 'next/navigation';
import { developmentWorkspace, workspaceId } from '../../../../../_workspace/config';
import { dealMovesAdmitted } from '../../../../../apix/crm/_shared/deal-moves.mjs';
import { SignedInSalesPipeline } from '../../../../../_workspace/sales';

/** One default pipeline. No unreviewed free-text `?pipeline=` transport. */
export default async function PipelinePage({ params }: { params: Promise<{ projectId: string }> }) {
  const projectId = workspaceId((await params).projectId);
  const host = developmentWorkspace();
  if (process.env.CRM_WEB_SALES_HOST !== 'enabled' || !projectId || !host) notFound();
  return <SignedInSalesPipeline tenantId={host.tenantId} resolveScope={host.resolveScope} projectId={projectId} moves={dealMovesAdmitted()} />;
}
