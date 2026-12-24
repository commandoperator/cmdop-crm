import { privateHead, readDuplicates } from "../../../../../../../../_shared/duplicates.mjs";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ tenant_id: string; project_id: string; kind: string; record_id: string }> };

export async function GET(request: Request, context: Context) {
  return readDuplicates(request, await context.params);
}
export const HEAD = privateHead;
