import { leadConversion } from "../../../../../../../../../_shared/lead-convert.mjs";

export const dynamic = "force-dynamic";
type Selection = { tenant_id: string; project_id: string; lead_id: string };

export async function POST(request: Request, context: { params: Promise<Selection> }) {
  return leadConversion(request, await context.params, true);
}
