import { leadAttachment } from "../../../../../../../../_shared/lead-convert.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; lead_id: string };

export async function POST(request: Request, context: { params: Promise<Selection> }) {
  return leadAttachment(request, await context.params);
}
