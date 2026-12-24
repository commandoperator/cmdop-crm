import { notFound } from 'next/navigation';
import { developmentWorkspace, workspaceId } from '../../../../../../_workspace/config';
import { dealMovesAdmitted } from '../../../../../../apix/crm/_shared/deal-moves.mjs';
import { SignedInSalesDeal } from '../../../../../../_workspace/sales';

/** No guessed record IDs, and commands only where the deployment turned them on (`Deploy.deal_moves`). */
export default async function DealPage({ params }: {
  params: Promise<{ projectId: string; dealId: string }>;
}) {
  const { projectId: rawProject, dealId: rawDeal } = await params;
  const projectId = workspaceId(rawProject);
  const dealId = workspaceId(rawDeal);
  const host = developmentWorkspace();
  if (process.env.CRM_WEB_SALES_HOST !== 'enabled' || !projectId || !dealId || !host) notFound();
  // This adds a REVIEW PREVIEW, never a write. No persistent Compose sets
  // these independent server-only flags. A future command admission is a
  // distinct human gate, not permission inferred from this page.
  const previewEnabled = process.env.CRM_WEB_STAGE === 'integration' &&
    process.env.CRM_WEB_SALES_REVIEW_HOST === 'enabled' &&
    process.env.CRM_WEB_SALES_HOST === 'enabled';
  return <SignedInSalesDeal tenantId={host.tenantId} resolveScope={host.resolveScope} projectId={projectId} dealId={dealId}
    reviewPreviewEnabled={previewEnabled} moves={dealMovesAdmitted()} />;
}
