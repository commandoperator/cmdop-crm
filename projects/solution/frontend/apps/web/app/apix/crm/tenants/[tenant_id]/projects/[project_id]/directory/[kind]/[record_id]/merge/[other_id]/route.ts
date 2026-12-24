import { mergePeople, privateHead, readMergeReview } from "../../../../../../../../../_shared/duplicates.mjs";

export const dynamic = "force-dynamic";
type Context = { params: Promise<{ tenant_id: string; project_id: string; kind: string; record_id: string; other_id: string }> };

export async function GET(request: Request, context: Context) {
  return readMergeReview(request, await context.params);
}
export async function POST(request: Request, context: Context) {
  return mergePeople(request, await context.params);
}
export const HEAD = privateHead;
