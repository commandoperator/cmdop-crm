import { uuid } from "../../../../../../../../../../_shared/private-read.mjs";
import { writePrivate } from "../../../../../../../../../../_shared/private-write.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; source_id: string };

// A one-use link to one file of this conversation on the files origin. Django checks the
// reader's mail grant and signs it for 60 s; this host forwards exactly `ref` and passes only a link on our files origin.
export async function POST(request: Request, context: { params: Promise<Selection> }) {
  const { tenant_id, project_id, source_id } = await context.params;
  const tenant = tenant_id.toLowerCase();
  const project = project_id.toLowerCase();
  const source = source_id.toLowerCase();
  const origin = process.env.CRM_FILES_ORIGIN ?? "";
  if (!/^https:\/\/[^/]+$/.test(origin) || !uuid.test(source)) return Response.json({ detail: "Not found." }, { status: 404 });
  const path = `/apix/crm/tenants/${tenant}/projects/${project}/workspace/inbox/threads/${source}/files/link/`;
  return writePrivate(request, [tenant, project, source], path, "Files", ["ref:text"], "Files are not available.",
    result => {
      if (typeof result?.url !== "string" || !result.url.startsWith(origin + "/f/") || result.url.length > 2200
          || !Number.isSafeInteger(result.expiresIn) || result.expiresIn < 1 || result.expiresIn > 300) return null;
      return { url: result.url, expiresIn: result.expiresIn };
    }, { signedStages: true, maxBytes: 2048 });
}
