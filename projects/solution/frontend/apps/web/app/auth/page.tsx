import { notFound } from 'next/navigation';

import { productionOrigin } from '@reforms-crm/deployment-profiles';

import { liveSignInFromPreview } from '../_lib/sign-in-transport';
import { developmentWorkspace } from '../_workspace/config';
import { RcSignIn } from '../_workspace/rc-sign-in';
import { CrmSignIn } from '../_workspace/sign-in';

export default function AuthPage() {
  if (!developmentWorkspace()) notFound();
  if (process.env.CRM_WEB_STAGE === 'rc') return <RcSignIn liveOrigin={liveSignInFromPreview()} />;
  return <CrmSignIn sourceUrl={process.env.CRM_WEB_STAGE === 'production' ? productionOrigin : '/'} />;
}
