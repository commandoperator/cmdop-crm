import { readAccess, privateHead } from "../../../../../../_shared/calls.mjs";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ tenant_id: string; project_id: string }> };

export async function GET(request: Request, context: Context) {
  return readAccess(request, await context.params);
}
export const HEAD = privateHead;
