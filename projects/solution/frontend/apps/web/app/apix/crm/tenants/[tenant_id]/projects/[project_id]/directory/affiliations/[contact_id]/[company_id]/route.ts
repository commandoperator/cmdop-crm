import { writePrivate } from "../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; contact_id: string; company_id: string };

// Link a person and a company of this project, or take the link off. Django checks the grant and both records.
export async function PUT(request: Request, context: { params: Promise<Selection> }) {
  const params = await context.params;
  const [tenant, project, contact, company] = [params.tenant_id, params.project_id, params.contact_id, params.company_id].map(id => id.toLowerCase()) as [string, string, string, string];
  return writePrivate(request, [tenant, project, contact, company], `/apix/crm/tenants/${tenant}/projects/${project}/directory/affiliations/${contact}/${company}/`,
    "People", ["commandId", "active:flag", "expectedVersion:count"], "This link changed. Look at it again.", (result, sent) =>
      result?.contactId === contact && result.companyId === company && result.active === sent.active && Number.isSafeInteger(result.relationVersion) && result.relationVersion >= 1
        ? { contactId: contact, companyId: company, active: sent.active, relationVersion: result.relationVersion } : null,
    { signedStages: true, method: "PUT", invalid: "They are already linked, or the link is already off." });
}
