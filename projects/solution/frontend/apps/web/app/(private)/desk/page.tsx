import { developmentWorkspace } from '../../_workspace/config';
import { SignedInProjects } from '../../_workspace/projects';

export default function DeskPage() {
  return <SignedInProjects resolveScope={(process.env.CRM_WEB_STAGE === 'rc' || process.env.CRM_WEB_STAGE === 'production')} tenantId={developmentWorkspace()?.tenantId ?? null}
    sales={process.env.CRM_WEB_SALES_HOST === 'enabled'} />;
}
