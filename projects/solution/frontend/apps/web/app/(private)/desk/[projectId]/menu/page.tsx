import { notFound } from 'next/navigation';

import { workspaceId } from '../../../../_workspace/config';
import { WorkspaceMenu } from '../../../../_workspace/menu';

/** The phone's sidebar step as an address; Back from every list comes here. Reads nothing. */
export default async function MenuPage({ params }: { params: Promise<{ projectId: string }> }) {
  if (!workspaceId((await params).projectId)) notFound();
  return <WorkspaceMenu />;
}
