import { releaseSeat } from "../../../../../../../../_shared/calls.mjs";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ tenant_id: string; project_id: string; room_id: string }> };

export async function POST(request: Request, context: Context) {
  return releaseSeat(request, await context.params);
}
