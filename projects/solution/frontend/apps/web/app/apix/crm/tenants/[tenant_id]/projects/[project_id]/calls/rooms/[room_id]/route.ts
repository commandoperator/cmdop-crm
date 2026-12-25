import { readDetail, privateHead } from "../../../../../../../_shared/calls.mjs";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ tenant_id: string; project_id: string; room_id: string }> };

export async function GET(request: Request, context: Context) {
  return readDetail(request, await context.params);
}
export const HEAD = privateHead;
